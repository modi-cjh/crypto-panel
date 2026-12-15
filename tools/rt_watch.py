#!/usr/bin/env python3
"""REAL-TIME WATCH (shadow first): watch OKX public prices every ~3 s and decide when the live trader (okx-live@run) or the
AI supervisor (okx-ai-supervisor@check) SHOULD be started early. Design: docs in deploy/live/README.md (实时盯盘).

What it does, and nothing more:
  * every OKX_RT_INTERVAL_S seconds (default 3, minimum 2) ONE public GET /api/v5/market/tickers?instType=SWAP (no key,
    no signature, www.okx.com then aws.okx.com). It never imports the trader's OKX client, never reads /etc/modi-okx-live
    or any environment key, and never calls a private endpoint.
  * reads <data>/okx_live/summary.json READ-ONLY (equity, day_start, positions, open_mirrors) whenever it changes.
    Program positions = open_mirrors with a matching summary position flagged ours=true. Positions with ours=false (the
    manual ETH position) never get stop / move logic; they only count in the account equity estimate (as on OKX).
  * triggers (target 'trader' unless noted):
      day_loss     estimated equity (summary equity + Σ contracts × ctVal × price change since the summary) ≤ day_start × 0.78
      near_stop    a program position's price within 0.2 R of its stop (R = live_dist, adverse side; beyond the stop counts)
      adverse_r    ≥ 0.5 R against a program position within 5 min
      sharp_move   ≥ 1.5 % in 1 min or ≥ 3 % in 5 min against a program position (majors: 0.8 % / 1.5 %)
      stop_missing a program position whose open_mirrors record has no stop
      btc_shock    BTC ≥ 1.5 % in 5 min or ≥ 3 % in 15 min, either way → target 'supervisor' (market level)
  * limits (per target, hard-coded): ≥ 5 min between starts, ≤ 4 per rolling hour, ≤ 30 per UTC day; per trigger key
    (position + type) 30 min cooldown; inside the signal window H:01:30–H:10:00 UTC only day_loss counts; stale inputs
    (summary older than 20 min, no successful price poll for 30 s) → evaluate nothing, log the stale state.
  * every decision is one JSON line in <state>/events.jsonl (bounded: rotated to events.jsonl.1 at 2 MB) with
    would_trigger and, when not, suppressed = cooldown / signal_window / min_gap / hourly_cap / daily_cap.
    A repeated suppression of the same key for the same reason is logged at most once per 5 min.
  * <state>/status.json (heartbeat, counts per UTC day, last event, price / summary health) every 30 s.

MODES (OKX_RT_MODE): 'shadow' (default; also for unset / any other value) only logs. 'trigger' additionally writes
<state>/trigger (trader) or <state>/trigger-supervisor; the path units okx-rt-watch.path / okx-rt-supervisor.path start the
units. In shadow mode no trigger file is ever written. The watcher never changes stops, never places / cancels orders:
a started okx-live@run does all of that with its own rules (master switch, AI gate, 25 % hard stop, lock, dry-run).
Log content: lower-case keys, instrument ids, numbers and ISO times only (no ids / hashes / URLs) so it cannot trip the
live.json secret check (live_sync.secret_problems) if it is ever published.
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

DATA_DIR = Path('/var/lib/modi-okx-live')
STATE_DIR = Path('/var/lib/modi-okx-rt')
HOSTS = ('https://www.okx.com', 'https://aws.okx.com')
TICKERS_PATH = '/api/v5/market/tickers?instType=SWAP'
UA = 'modi-okx-rt-watch (public read-only)'
INTERVAL_S, MIN_INTERVAL_S = 3.0, 2.0
STATUS_EVERY_S = 30

# triggers
DAY_LOSS = .22
NEAR_STOP_R = .2
ADVERSE_R, ADVERSE_WINDOW_S = .5, 300
SHARP = ((60, .015), (300, .03))                    # (window s, move) for ordinary coins
SHARP_MAJOR = ((60, .008), (300, .015))
MAJORS = ('BTC', 'ETH', 'SOL', 'BNB', 'XRP', 'DOGE')
BTC_INST = 'BTC-USDT-SWAP'
BTC_SHOCK = ((300, .015), (900, .03))
WINDOW_S = 900                                      # longest window kept (BTC 15 min); held coins need 5 min

# limits
MIN_GAP_S, HOUR_CAP, DAY_CAP = 300, 4, 30
KEY_COOLDOWN_S = 1800
SIGNAL_WINDOW = (90, 600)                           # seconds after the full hour, UTC (H:01:30–H:10:00)
SUMMARY_MAX_AGE_S, PRICE_MAX_AGE_S = 1200, 30
REPEAT_LOG_S = 300
STALE_LOG_S = 600

EVENTS, STATUS, STATE = 'events.jsonl', 'status.json', 'limits.json'
TRIGGER_FILE = {'trader': 'trigger', 'supervisor': 'trigger-supervisor'}
MAX_LOG_BYTES = 2_000_000
UTC7 = timezone(timedelta(hours=7))


def rt_mode(env=os.environ):
    """'trigger' only when set exactly (case-insensitive); anything else, including unset, is 'shadow'."""
    return 'trigger' if str(env.get('OKX_RT_MODE', '')).strip().lower() == 'trigger' else 'shadow'


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def parse_ts(v):
    try:
        t = datetime.fromisoformat(str(v).replace('Z', '+00:00'))
    except ValueError:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()


def num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float('inf') else None


def base(inst):
    return str(inst).split('-')[0]


def in_signal_window(ts):
    s = int(ts) % 3600
    return SIGNAL_WINDOW[0] <= s < SIGNAL_WINDOW[1]


def utc_day(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime('%Y-%m-%d')


def public_tickers(timeout=8):
    """One public GET (no key, no signature). Returns {instId: last price}. Raises on failure after trying both hosts."""
    err = None
    for host in HOSTS:
        try:
            req = urllib.request.Request(host + TICKERS_PATH, headers={'User-Agent': UA}, method='GET')
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = json.loads(r.read(3_000_000).decode('utf-8', 'replace'))
            if str(body.get('code')) != '0':
                raise ValueError('okx code')
            out = {}
            for row in body.get('data') or []:
                px = num(row.get('last'))
                if px and px > 0 and isinstance(row.get('instId'), str):
                    out[row['instId']] = px
            if out:
                return out
            raise ValueError('empty')
        except (OSError, ValueError, urllib.error.URLError) as e:
            err = e
    raise RuntimeError(type(err).__name__ if err else 'no host')


def position_dir(p):
    side, c = str(p.get('side') or 'net'), num(p.get('contracts')) or 0.0
    if side == 'long':
        return abs(c), 1
    if side == 'short':
        return abs(c), -1
    return abs(c), (1 if c > 0 else -1)


class Watcher:
    def __init__(self, data=DATA_DIR, state=STATE_DIR, fetch=public_tickers, clock=time.time, env=os.environ):
        self.data, self.dir = Path(data), Path(state)
        self.fetch, self.clock = fetch, clock
        self.mode = rt_mode(env)
        self.series = {}                     # inst → deque[(ts, px)]
        self.prices, self.price_at = {}, None
        self.summary, self.summary_mtime, self.summary_at = None, None, None
        self.baseline = {}                   # inst → price at the summary
        self.fired = {'trader': [], 'supervisor': []}
        self.key_fired, self.key_logged = {}, {}
        self.stale_reason, self.stale_logged = None, 0.0
        self.status_at = 0.0
        self.last_event = None
        self.counts = {'day': None, 'would_trigger': 0, 'suppressed': 0}
        self.fetch_errors = 0
        self.load_state()

    # ---- persistence (limits survive a restart) ----
    def load_state(self):
        try:
            st = json.loads((self.dir / STATE).read_text())
            now = self.clock()
            for t in self.fired:
                self.fired[t] = [float(x) for x in st.get('fired', {}).get(t, []) if now - float(x) < 86400 * 2]
            self.key_fired = {str(k): float(v) for k, v in (st.get('keys') or {}).items() if now - float(v) < KEY_COOLDOWN_S}
            c = st.get('counts') or {}
            if c.get('day') == utc_day(now):
                self.counts = {'day': c['day'], 'would_trigger': int(c.get('would_trigger') or 0), 'suppressed': int(c.get('suppressed') or 0)}
            self.last_event = st.get('last_event')
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def save_state(self):
        self.write_json(STATE, {'fired': self.fired, 'keys': self.key_fired, 'counts': self.counts, 'last_event': self.last_event})

    def write_json(self, name, obj):
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.dir / ('.' + name + '.tmp')
        tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(',', ':')) + '\n')
        os.replace(tmp, self.dir / name)

    def append(self, rec):
        self.dir.mkdir(parents=True, exist_ok=True)
        path = self.dir / EVENTS
        try:
            if path.stat().st_size > MAX_LOG_BYTES:
                os.replace(path, self.dir / (EVENTS + '.1'))
        except OSError:
            pass
        with open(path, 'a') as f:
            f.write(json.dumps(rec, ensure_ascii=False, separators=(',', ':')) + '\n')

    # ---- inputs ----
    def read_summary(self):
        path = self.data / 'okx_live' / 'summary.json'
        try:
            st = path.stat()
            mtime = (st.st_mtime_ns, st.st_size, st.st_ino)      # the trader replaces the file (new inode)
        except OSError:
            self.summary = None
            return
        if mtime == self.summary_mtime and self.summary is not None:
            return
        try:
            s = json.loads(path.read_text())
            assert isinstance(s, dict)
        except (OSError, ValueError, AssertionError):
            return                                            # keep the last one; its age makes it stale in time
        self.summary, self.summary_mtime, self.summary_at = s, mtime, parse_ts(s.get('updated_at'))
        self.baseline = {}
        for p in s.get('positions') or []:
            if isinstance(p, dict) and isinstance(p.get('inst'), str):
                px = num(p.get('markPx'))
                if px and px > 0:
                    self.baseline[p['inst']] = px
                elif p['inst'] in self.prices:
                    self.baseline[p['inst']] = self.prices[p['inst']]

    def program_positions(self):
        """[(mirror, inst, side ±1)] for open mirrors that match a summary position flagged ours=true (same inst and, when
        hedged, the same posSide). ours=false positions are never returned."""
        s = self.summary or {}
        ours = [p for p in s.get('positions') or [] if isinstance(p, dict) and p.get('ours') is True]
        out = []
        for m in s.get('open_mirrors') or []:
            if not isinstance(m, dict) or m.get('status', 'open') != 'open':
                continue
            inst, side = m.get('inst'), m.get('side')
            if side not in (1, -1) or not isinstance(inst, str):
                continue
            ps = str(m.get('posSide') or 'net')
            if any(p['inst'] == inst and (ps == 'net' or str(p.get('side') or 'net') in (ps, 'net')) for p in ours):
                out.append((m, inst, side))
        return out

    def poll_prices(self, now):
        try:
            px = self.fetch()
            assert isinstance(px, dict) and px
        except Exception:                      # noqa: BLE001 — network: count it, the staleness check stops decisions
            self.fetch_errors += 1
            return False
        self.prices, self.price_at, self.fetch_errors = px, now, 0
        keep = {BTC_INST} | {inst for _, inst, _ in self.program_positions()}
        for inst in keep:
            if inst in px:
                d = self.series.setdefault(inst, deque())
                d.append((now, px[inst]))
                while d and now - d[0][0] > WINDOW_S:
                    d.popleft()
        for inst in [i for i in self.series if i not in keep]:
            del self.series[inst]
        for p in (self.summary or {}).get('positions') or []:
            if isinstance(p, dict) and p.get('inst') in px and p['inst'] not in self.baseline:
                self.baseline[p['inst']] = px[p['inst']]
        return True

    def window(self, inst, secs, now):
        return [p for t, p in self.series.get(inst, ()) if now - t <= secs]

    # ---- estimates ----
    def equity_estimate(self):
        s = self.summary or {}
        eq = num(s.get('equity'))
        if eq is None:
            return None
        for p in s.get('positions') or []:
            if not isinstance(p, dict):
                continue
            inst = p.get('inst')
            b, px, ct = self.baseline.get(inst), self.prices.get(inst), num(p.get('ctVal')) or 0.0
            if b is None or px is None:
                continue
            n, d = position_dir(p)
            eq += n * ct * (px - b) * d
        return eq

    # ---- triggers ----
    def candidates(self, now):
        s, ev = self.summary or {}, []
        eq, ds = self.equity_estimate(), num(s.get('day_start'))
        same_day = self.summary_at is not None and datetime.fromtimestamp(self.summary_at, UTC7).date() == datetime.fromtimestamp(now, UTC7).date()
        if eq is not None and ds and ds > 0 and same_day and not s.get('halted'):
            loss = (ds - eq) / ds
            if loss >= DAY_LOSS:
                ev.append(dict(type='day_loss', inst='-', key='account|day_loss', target='trader',
                               data=dict(est_equity=round(eq, 2), day_start=round(ds, 2), day_loss=round(loss, 4), limit=DAY_LOSS,
                                         summary_equity=num(s.get('equity')))))
        for m, inst, side in self.program_positions():
            px = self.prices.get(inst)
            stop, r = num(m.get('stop')), num(m.get('live_dist'))
            if not r or r <= 0:
                e0, s0 = num(m.get('entry')), num(m.get('init_stop'))
                r = abs(e0 - s0) if e0 and s0 else None
            tag = f"{inst}|{m.get('posSide') or 'net'}"
            if not stop or stop <= 0:
                ev.append(dict(type='stop_missing', inst=inst, key=tag + '|stop_missing', target='trader',
                               data=dict(side=side, price=px, stop=m.get('stop'))))
            if px is None:
                continue
            if stop and stop > 0 and r:
                dist = (px - stop) * side
                if dist <= NEAR_STOP_R * r:
                    ev.append(dict(type='near_stop', inst=inst, key=tag + '|near_stop', target='trader',
                                   data=dict(side=side, price=px, stop=stop, r=round(r, 8), dist_r=round(dist / r, 3), limit_r=NEAR_STOP_R)))
            w5 = self.window(inst, ADVERSE_WINDOW_S, now)
            if r and w5:
                ref = max(w5) if side == 1 else min(w5)
                move = (ref - px) * side
                if move >= ADVERSE_R * r:
                    ev.append(dict(type='adverse_r', inst=inst, key=tag + '|adverse_r', target='trader',
                                   data=dict(side=side, price=px, ref=ref, r=round(r, 8), move_r=round(move / r, 3),
                                             limit_r=ADVERSE_R, window_s=ADVERSE_WINDOW_S)))
            for secs, lim in (SHARP_MAJOR if base(inst) in MAJORS else SHARP):
                w = self.window(inst, secs, now)
                if not w:
                    continue
                ref = max(w) if side == 1 else min(w)
                pct = (ref - px) * side / ref
                if pct >= lim:
                    ev.append(dict(type='sharp_move', inst=inst, key=tag + '|sharp_move', target='trader',
                                   data=dict(side=side, price=px, ref=ref, move_pct=round(pct * 100, 3), limit_pct=round(lim * 100, 3),
                                             window_s=secs, major=base(inst) in MAJORS)))
                    break
        px = self.prices.get(BTC_INST)
        if px:
            for secs, lim in BTC_SHOCK:
                w = self.window(BTC_INST, secs, now)
                if not w:
                    continue
                hi, lo = max(w), min(w)
                up, down = (px - lo) / lo, (hi - px) / hi
                pct, ref = (up, lo) if up >= down else (-down, hi)
                if abs(pct) >= lim:
                    ev.append(dict(type='btc_shock', inst=BTC_INST, key='market|btc_shock', target='supervisor',
                                   data=dict(price=px, ref=ref, move_pct=round(pct * 100, 3), limit_pct=round(lim * 100, 3), window_s=secs)))
                    break
        return ev

    # ---- limits ----
    def limit_reason(self, target, now):
        f = [t for t in self.fired[target] if now - t < 86400 * 2]
        self.fired[target] = f
        if f and now - f[-1] < MIN_GAP_S:
            return 'min_gap'
        if sum(1 for t in f if now - t < 3600) >= HOUR_CAP:
            return 'hourly_cap'
        if sum(1 for t in f if utc_day(t) == utc_day(now)) >= DAY_CAP:
            return 'daily_cap'
        return None

    def decide(self, events, now):
        """Apply cooldown → signal window → per-target limits. Events of one poll for the same target share one start."""
        started, out = {}, []
        for e in events:
            last = self.key_fired.get(e['key'])
            if last is not None and now - last < KEY_COOLDOWN_S:
                reason = 'cooldown'
            elif e['type'] != 'day_loss' and in_signal_window(now):
                reason = 'signal_window'
            elif e['target'] in started:
                reason = None
            else:
                reason = self.limit_reason(e['target'], now)
                if reason is None:
                    started[e['target']] = True
            out.append((e, reason))
        for target in started:
            self.fired[target].append(now)
        return out

    # ---- actions ----
    def fire(self, target, now, events):
        """Trigger mode only: the path unit starts the unit on close-after-write of this file (plain write, not rename)."""
        if self.mode != 'trigger':
            return False
        self.dir.mkdir(parents=True, exist_ok=True)
        with open(self.dir / TRIGGER_FILE[target], 'w') as f:
            f.write(json.dumps(dict(at=iso(now), types=sorted({e['type'] for e in events})), separators=(',', ':')) + '\n')
        return True

    def count(self, now, would):
        day = utc_day(now)
        if self.counts['day'] != day:
            self.counts = {'day': day, 'would_trigger': 0, 'suppressed': 0}
        self.counts['would_trigger' if would else 'suppressed'] += 1

    def tick(self):
        now = self.clock()
        self.read_summary()
        got = self.poll_prices(now)
        stale = self.stale(now)
        if stale:
            if stale != self.stale_reason or now - self.stale_logged >= STALE_LOG_S:
                self.append(dict(ts=iso(now), mode=self.mode, type='stale', reason=stale, would_trigger=False,
                                 summary_age_s=None if self.summary_at is None else round(now - self.summary_at),
                                 price_age_s=None if self.price_at is None else round(now - self.price_at)))
                self.stale_logged = now
            self.stale_reason = stale
            self.maybe_status(now)
            return []
        if self.stale_reason:
            self.append(dict(ts=iso(now), mode=self.mode, type='fresh', reason=self.stale_reason, would_trigger=False))
            self.stale_reason = None
        logged, fire = [], {}
        for e, reason in self.decide(self.candidates(now), now):
            would = reason is None
            if not would:
                lk = (e['key'], reason)
                if now - self.key_logged.get(lk, -1e18) < REPEAT_LOG_S:
                    continue
                self.key_logged[lk] = now
            else:
                self.key_fired[e['key']] = now
                fire.setdefault(e['target'], []).append(e)
            rec = dict(ts=iso(now), mode=self.mode, type=e['type'], inst=e['inst'], target=e['target'],
                       would_trigger=would, suppressed=reason, signal_window=in_signal_window(now), **e['data'])
            self.append(rec)
            self.count(now, would)
            self.last_event = dict(ts=rec['ts'], type=e['type'], inst=e['inst'], target=e['target'], would_trigger=would, suppressed=reason)
            logged.append(rec)
        for target, evs in fire.items():
            self.fire(target, now, evs)
        self.key_logged = {k: t for k, t in self.key_logged.items() if now - t < REPEAT_LOG_S}
        self.key_fired = {k: t for k, t in self.key_fired.items() if now - t < KEY_COOLDOWN_S}
        if logged:
            self.save_state()
        self.maybe_status(now, force=bool(logged))
        return logged

    def stale(self, now):
        if self.summary is None or self.summary_at is None:
            return 'summary_missing'
        if now - self.summary_at > SUMMARY_MAX_AGE_S:
            return 'summary_old'
        if self.price_at is None or now - self.price_at > PRICE_MAX_AGE_S:
            return 'prices_missing'
        return None

    def status(self, now):
        eq, ds = self.equity_estimate(), num((self.summary or {}).get('day_start'))
        if self.counts['day'] != utc_day(now):
            self.counts = {'day': utc_day(now), 'would_trigger': 0, 'suppressed': 0}
        return dict(updated_at=iso(now), mode=self.mode, count_day='utc', day=self.counts['day'],
                    would_trigger_today=self.counts['would_trigger'], suppressed_today=self.counts['suppressed'],
                    trader_starts_hour=sum(1 for t in self.fired['trader'] if now - t < 3600),
                    prices_ok=self.price_at is not None and now - self.price_at <= PRICE_MAX_AGE_S,
                    price_age_s=None if self.price_at is None else round(now - self.price_at),
                    summary_ok=self.summary_at is not None and now - self.summary_at <= SUMMARY_MAX_AGE_S,
                    summary_age_s=None if self.summary_at is None else round(now - self.summary_at),
                    stale=self.stale(now), program_positions=len(self.program_positions()),
                    est_equity=None if eq is None else round(eq, 2),
                    day_loss=None if eq is None or not ds else round((ds - eq) / ds, 4),
                    last_event=self.last_event)

    def maybe_status(self, now, force=False):
        if force or now - self.status_at >= STATUS_EVERY_S:
            self.write_json(STATUS, self.status(now))
            self.status_at = now
            if self.counts['day']:
                self.save_state()

    def run(self, interval, stop=None):
        self.append(dict(ts=iso(self.clock()), mode=self.mode, type='start', would_trigger=False, interval_s=interval))
        while not (stop and stop()):
            t0 = time.monotonic()
            try:
                self.tick()
            except Exception as e:             # noqa: BLE001 — never crash-loop on a bad file; log the class only
                print(f'实时盯盘：本轮出错（{type(e).__name__}），继续', file=sys.stderr)
            time.sleep(max(.2, interval - (time.monotonic() - t0)))


def public_view(status):
    """Whitelisted copy of status.json for the read API (/rt.json). None when missing / malformed."""
    if not isinstance(status, dict) or not isinstance(status.get('updated_at'), str):
        return None
    keep = ('updated_at', 'mode', 'count_day', 'day', 'would_trigger_today', 'suppressed_today', 'prices_ok', 'summary_ok', 'stale',
            'program_positions')
    out = {k: status.get(k) for k in keep if k in status}
    if out.get('mode') not in ('shadow', 'trigger'):
        return None
    le = status.get('last_event')
    if isinstance(le, dict):
        out['last_event'] = {k: le.get(k) for k in ('ts', 'type', 'inst', 'target', 'would_trigger', 'suppressed')
                             if isinstance(le.get(k), (str, bool, type(None)))}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description='MODI 实时盯盘（默认影子模式：只记录，不触发）')
    ap.add_argument('--data', default=str(DATA_DIR))
    ap.add_argument('--state', default=str(STATE_DIR))
    ap.add_argument('--once', action='store_true', help='只跑一轮（调试）')
    a = ap.parse_args(argv)
    try:
        interval = max(MIN_INTERVAL_S, float(os.environ.get('OKX_RT_INTERVAL_S') or INTERVAL_S))
    except ValueError:
        interval = INTERVAL_S
    w = Watcher(a.data, a.state)
    print(f'实时盯盘启动：模式 {w.mode}，每 {interval:g} 秒读一次 OKX 公共行情', flush=True)
    if a.once:
        for rec in w.tick():
            print(json.dumps(rec, ensure_ascii=False))
        w.maybe_status(w.clock(), force=True)
        return 0
    w.run(interval)
    return 0


if __name__ == '__main__':
    sys.exit(main())
