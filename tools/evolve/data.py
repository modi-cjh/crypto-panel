"""Data layer: real OKX 1H candles (public endpoints, no keys), cached between runs (GitHub Actions cache).

- The coins: the UNIVERSE_SIZE most traded USDT perpetuals (crypto only, 24h quote volume) that have traded for the
  whole window, chosen once and kept in <data>/evolve/universe.json so the paper account replays on a fixed set.
  A coin that stops updating (delisted) is dropped from the shared timeline.

- First run back-fills WINDOW_DAYS; later runs fetch only the new bars. Only closed bars (confirm == 1) are kept.
- All instruments share one timeline (timestamps present for every instrument).
- Each row keeps the quote volume (USDT); caches written before volume was stored are back-filled again once.
- Every series except BTC gets BTC as its `ref` (relative-strength species).
- Contract mode: each series carries its OKX contract spec (ctVal, lotSz, minSz; kept in universe.json) and its funding
  rates {ts: rate}. OKX serves about 3 months of funding history, so the cache keeps every rate it has seen; hours
  before the oldest known rate use the default FUNDING_DEFAULT every 8 hours.
- The window is split by time: TRAIN_SHARE for training, TEST_SHARE out-of-sample (the gate strategies are bred against),
  and the last part is the final check: never used for fitness or breeding, only to decide who may join the team.
"""
import json
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from execution import Series, BAR_15M

INSTRUMENTS = ['BTC-USDT-SWAP', 'ETH-USDT-SWAP', 'SOL-USDT-SWAP', 'XRP-USDT-SWAP', 'DOGE-USDT-SWAP']   # fallback / tests
UNIVERSE_SIZE = 50        # 2026-11-15: 86 → 50 (user); the live mirror caps its scan at the same number (okx_demo_trader.SCAN_LIMIT)
WORKERS = 4           # parallel downloads; the shared pacing below keeps the total under OKX's rate limit
WINDOW_DAYS = 365
TRAIN_SHARE = .6
TEST_SHARE = .2         # the rest (20 %) is the final check
WARMUP = 250          # bars used only to warm indicators up before the training window
HOUR = 3600_000
# Base bar of the series (execution 15-MINUTE TIMEFRAME): '1H' for the existing system (unchanged: same requests, cache
# file and window), '15m' for the 15-minute lab. OKX bar name, bar length (ms), default window (days). 15m keeps a shorter
# window: a year of 15m bars is 35k rows per coin and about 350 history requests each to back-fill; 120 days ≈ 11.5k
# rows (about the size of the 1H year) and ≈ 115 requests per coin, once (later runs fetch only the new bars).
BARS = {'1H': ('1H', HOUR, WINDOW_DAYS), '15m': ('15m', BAR_15M, 120)}
REF = 'BTC-USDT-SWAP'
FUNDING_DEFAULT = .0001   # OKX's base funding rate per 8 hours, used where no history exists
_next = 0.0
_lock = threading.Lock()


class DeadlineExceeded(RuntimeError):
    """A request was not started, or was cut off, because the caller's deadline was reached."""


def okx_get(path, retries=4, demo=False, deadline=None):
    """GET a public OKX endpoint with curl, paced well under the history-candles limit (20 requests / 2 s).
    deadline (time.monotonic() seconds; None = no limit, GitHub's run.py): nothing in here outlasts it — the pacing wait,
    a running curl (killed) and the retry sleeps are all cut to the time left, then DeadlineExceeded is raised."""
    global _next

    def left():
        if deadline is None:
            return None
        s = deadline - time.monotonic()
        if s <= 0:
            raise DeadlineExceeded(f'deadline reached: {path.split("?")[0]}')
        return s
    for attempt in range(retries):
        left()
        with _lock:                       # one request every 0.12 s across all threads (limit: 20 per 2 s)
            slot = max(_next, time.monotonic())
            _next = slot + .12
        wait = slot - time.monotonic()
        if wait > 0:
            time.sleep(wait if deadline is None else min(wait, left()))
        try:
            head = ['-H', 'x-simulated-trading: 1'] if demo else []       # demo = OKX demo-trading environment (public data, no keys)
            s = left()
            limit = {} if s is None else {'timeout': s}                   # kills curl itself, whatever it is stuck in
            out = subprocess.run(['curl', '-sS', '-m', '20', *head, 'https://www.okx.com/api/v5/' + path], capture_output=True, text=True, check=True, **limit).stdout
            body = json.loads(out)
            if body.get('code') == '0':
                return body['data']
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError):
            pass
        time.sleep(1 + attempt if deadline is None else min(1 + attempt, left()))
    raise RuntimeError(f'OKX request failed: {path.split("?")[0]}')


def _write_cache(path, text):
    """Replace a cache file atomically: a run killed while writing must not leave a truncated file that every later run
    fails to parse. The tmp name is fixed per file, so a leftover is overwritten next time."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name('.' + path.name + '.tmp')
    tmp.write_text(text)
    os.replace(tmp, path)


def _rows(raw):
    """[ts, open, high, low, close, quote volume] for closed bars (OKX: r[7] = volCcyQuote, r[8] = confirm)."""
    return [[int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[7]) if len(r) > 7 else 0.0]
            for r in raw if len(r) < 9 or r[8] == '1']


def update_candles(cache_dir, inst, now_ms, get=okx_get, bar='1H', window_days=None):
    """Load the cached candles for inst, append any new closed bars, trim to the window, save. Returns rows (oldest first).
    bar: '1H' (default, the existing system) or '15m' (the 15-minute lab, its own cache directory); window_days: None =
    BARS[bar] default."""
    okx_bar, step, days = BARS[bar]
    days = days if window_days is None else window_days
    path = Path(cache_dir) / f'{inst}.json'
    doc = json.loads(path.read_text()) if path.exists() else {}
    rows = doc.get('rows', [])
    if rows and len(rows[0]) < 6:      # cache from before volume was stored: fetch the window again
        rows = []
    if rows and doc.get('bar', '1H') != okx_bar:   # a cache of another bar size (wrong directory): start over
        rows = []
    have = {r[0] for r in rows}
    since = now_ms - days * 24 * HOUR
    last = rows[-1][0] if rows else since - step
    fresh = _rows(get(f'market/candles?instId={inst}&bar={okx_bar}&limit=300'))
    oldest = min((r[0] for r in fresh), default=now_ms)
    # Page backwards through history until the gap to the cache (or the window start) is filled.
    while oldest > last + step and oldest > since:
        page = _rows(get(f'market/history-candles?instId={inst}&bar={okx_bar}&after={oldest}&limit=100'))
        if not page:
            break
        fresh += page
        oldest = min(r[0] for r in page)
    rows += [r for r in fresh if r[0] not in have and r[0] >= since]
    rows = sorted({r[0]: r for r in rows if r[0] >= since}.values())
    _write_cache(path, json.dumps({'inst': inst, 'bar': okx_bar, 'rows': rows}, separators=(',', ':')))
    return rows


UNIVERSE_VERSION = 2      # 2: only coins that also trade on OKX demo trading (the mirror cannot follow the others)


def select_universe(now_ms, get=okx_get, size=UNIVERSE_SIZE, demo_get=None):
    """The `size` most traded crypto USDT perpetuals by 24h quote volume, listed for the whole window. BTC always included.
    With demo_get (a getter for the OKX demo environment), only coins that are live there too."""
    live = {d['instId']: d for d in get('public/instruments?instType=SWAP')
            if d.get('settleCcy') == 'USDT' and d.get('state') == 'live' and str(d.get('instCategory', '1')) == '1'}
    if demo_get:
        demo = {d['instId'] for d in demo_get('public/instruments?instType=SWAP') if d.get('state') == 'live'}
        live = {k: d for k, d in live.items() if k in demo}
    oldest = now_ms - (WINDOW_DAYS + 14) * 24 * HOUR
    ok = {k for k, d in live.items() if d.get('listTime') and int(d['listTime']) <= oldest}
    vol = {t['instId']: float(t.get('volCcy24h') or 0) * float(t.get('last') or 0) for t in get('market/tickers?instType=SWAP') if t['instId'] in ok}
    ranked = sorted(vol, key=vol.get, reverse=True)
    picked = [REF] + [k for k in ranked if k != REF][:size - 1]
    return picked


def universe(data_dir, now_ms, get=okx_get, with_specs=False):
    """The fixed coin list in <data>/evolve/universe.json; chosen on first use. with_specs: also (list, {inst: spec}),
    the contract specs being fetched once and kept in the same file."""
    path = Path(data_dir) / 'evolve' / 'universe.json'
    u = json.loads(path.read_text()) if path.exists() else None
    real = get is okx_get
    if not u or (real and u.get('version') != UNIVERSE_VERSION):
        u = dict(version=UNIVERSE_VERSION, chosen_at=now_ms,
                 rule=f'top {UNIVERSE_SIZE} USDT perpetuals by 24h volume, listed ≥ {WINDOW_DAYS} days, also on OKX demo trading',
                 instruments=select_universe(now_ms, get, demo_get=(lambda p: okx_get(p, demo=True)) if real else None))
    if len(u['instruments']) > UNIVERSE_SIZE:
        # A list chosen under a larger size keeps its order (most traded first, BTC leading) and is cut to the first
        # UNIVERSE_SIZE coins, so the evolution keeps the same coins rather than re-ranking on today's volume.
        u['instruments'] = u['instruments'][:UNIVERSE_SIZE]
        u['specs'] = {k: v for k, v in (u.get('specs') or {}).items() if k in u['instruments']}
        u['rule'] = f'top {UNIVERSE_SIZE} USDT perpetuals by 24h volume, listed ≥ {WINDOW_DAYS} days, also on OKX demo trading'
        u['trimmed_at'] = now_ms
    if with_specs and not u.get('specs'):
        meta = {d['instId']: d for d in get('public/instruments?instType=SWAP')}
        u['specs'] = {k: [float(meta[k]['ctVal']), float(meta[k]['lotSz']), float(meta[k]['minSz'])] for k in u['instruments'] if k in meta}
    if not path.exists() or with_specs or now_ms in (u.get('chosen_at'), u.get('trimmed_at')):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(u, indent=1))
    return (u['instruments'], u.get('specs', {})) if with_specs else u['instruments']


def update_funding(cache_dir, inst, now_ms, get=okx_get):
    """Cached settled funding rates [[ts, rate]] for inst, topped up with the newest pages from OKX."""
    path = Path(cache_dir) / 'funding' / f'{inst}.json'
    rows = json.loads(path.read_text())['rows'] if path.exists() else []
    have = {r[0] for r in rows}
    last = rows[-1][0] if rows else 0
    after, fresh = None, []
    for _ in range(12):                                   # about 3 months is all OKX keeps
        page = get(f'public/funding-rate-history?instId={inst}&limit=100' + (f'&after={after}' if after else ''))
        got = [[int(r['fundingTime']), float(r.get('realizedRate') or r['fundingRate'])] for r in page if int(r['fundingTime']) <= now_ms]
        fresh += got
        if not page or len(page) < 100 or min(int(r['fundingTime']) for r in page) <= last:
            break
        after = min(int(r['fundingTime']) for r in page)
    rows = sorted({r[0]: r for r in rows + [r for r in fresh if r[0] not in have]}.values())
    _write_cache(path, json.dumps(dict(inst=inst, rows=rows), separators=(',', ':')))
    return rows


def funding_map(rows, ts):
    """{ts: rate} for the bars in ts: the recorded rates, and FUNDING_DEFAULT every 8 hours before the first record."""
    first = rows[0][0] if rows else float('inf')
    out = {t: FUNDING_DEFAULT for t in ts if t < first and t % (8 * HOUR) == 0}
    known = dict(rows)
    out.update({t: known[t] for t in ts if t in known})
    return out


def load_series(data_dir, now_ms, get=okx_get, instruments=None, cache_dir=None, *, bar='1H'):
    """Update every instrument and return {inst: Series} on the shared timeline. Coins whose candles stopped
    (delisted, suspended) more than 3 hours before the freshest coin are left out.
    bar '15m' (the 15-minute lab): 15m candles, default cache <data>/evolve-15m/candles (never the 1H cache)."""
    contracts = instruments is None                       # the real universe trades in contract mode; fixed test lists do not
    specs = {}
    if contracts:
        instruments, specs = universe(data_dir, now_ms, get, with_specs=True)
    cache = Path(cache_dir) if cache_dir else Path(data_dir) / out_dir(bar) / 'candles'
    with ThreadPoolExecutor(WORKERS) as pool:
        got = dict(zip(instruments, pool.map(lambda inst: _safe_update(cache, inst, now_ms, get, bar), instruments)))
        funding = dict(zip(instruments, pool.map(lambda inst: _safe_funding(cache, inst, now_ms, get), instruments))) if contracts else {}
    return assemble(got, specs, funding, contracts, bar_ms=BARS[bar][1])


def out_dir(bar='1H'):
    """Output / state directory under <data>: 'evolve' for the 1H system, 'evolve-15m' for the 15-minute lab (its own
    state, dashboard and signals; the live follower keeps reading evolve/signals.json)."""
    return 'evolve' if (bar or '1H') == '1H' else f'evolve-{bar}'


STALE_HOURS = 3           # a coin whose last bar is more than this behind the freshest coin is left out (delisted / suspended)


def assemble(got, specs, funding, contracts=True, bar_ms=HOUR):
    """{inst: Series} on the shared timeline from the fetched rows ({inst: rows}, oldest first), the contract specs and
    the funding rows. Shared by load_series (GitHub run.py) and tools/evolve/signals_hourly.py (hourly server signals), so
    both build the same series from the same rows. Coins without rows, or STALE_HOURS behind the freshest, are left out;
    the timeline is the intersection of the remaining coins' timestamps."""
    per = {k: v for k, v in got.items() if v}
    newest = max(rows[-1][0] for rows in per.values())
    per = {k: v for k, v in per.items() if v[-1][0] >= newest - STALE_HOURS * HOUR}
    common = sorted(set.intersection(*(set(r[0] for r in rows) for rows in per.values())))
    keep = set(common)
    out = {}
    for inst, rows in per.items():
        rows = [r for r in rows if r[0] in keep]
        ts = [r[0] for r in rows]
        out[inst] = Series(inst, ts, [r[1] for r in rows], [r[2] for r in rows], [r[3] for r in rows], [r[4] for r in rows],
                           [r[5] for r in rows], spec=tuple(specs[inst]) if inst in specs else None,
                           funding=funding_map(funding[inst], ts) if contracts and funding.get(inst) is not None else None, bar_ms=bar_ms)
    ref = out.get(REF)
    for inst, s in out.items():
        if inst != REF:
            s.ref = ref
    return out


PRICE_TOLERANCE = .01     # a coin whose OKX demo price is further than this from the real price takes no new entry


def price_check(data_dir, bar_ts, get=okx_get, demo_get=None):
    """Compare every universe coin's OKX demo price with the real market. The demo order book is its own market: small
    coins there can sit 40 % or more away from the real price, so a paper signal cannot be followed. Coins further than
    PRICE_TOLERANCE away are blocked for new entries from `bar_ts` until they are back in line; the ranges are kept in
    universe.json ('price_off': {inst: [[from_ts, to_ts or None], ...]}) so the paper account replays the same way.
    Returns (ranges, {inst: deviation} for the coins blocked now)."""
    path = Path(data_dir) / 'evolve' / 'universe.json'
    u = json.loads(path.read_text())
    demo_get = demo_get or (lambda p: okx_get(p, demo=True))
    last = lambda rows: {t['instId']: float(t.get('last') or 0) for t in rows}
    try:
        live, demo = last(get('market/tickers?instType=SWAP')), last(demo_get('market/tickers?instType=SWAP'))
    except RuntimeError as e:                     # keep the previous state when the check itself fails
        print(f'模拟盘价格检查跳过: {e}')
        return u.get('price_off', {}), u.get('price_off_now', {})
    ranges, now_off = u.setdefault('price_off', {}), {}
    for inst in u['instruments']:
        lp, dp = live.get(inst, 0), demo.get(inst, 0)
        dev = dp / lp - 1 if lp > 0 and dp > 0 else None
        off = dev is None or abs(dev) > PRICE_TOLERANCE
        rs = ranges.setdefault(inst, [])
        if off:
            now_off[inst] = round(dev, 4) if dev is not None else None
            if not rs or rs[-1][1] is not None:
                rs.append([bar_ts, None])
        elif rs and rs[-1][1] is None:
            rs[-1][1] = bar_ts
        if not rs:
            ranges.pop(inst)
    u['price_off_now'] = now_off
    path.write_text(json.dumps(u, indent=1))
    return ranges, now_off


def _safe_update(cache, inst, now_ms, get, bar='1H'):
    try:
        return update_candles(cache, inst, now_ms, get, bar=bar)
    except RuntimeError as e:             # one coin failing must not stop the run
        print(f'跳过 {inst}: {e}')
        return []


def _safe_funding(cache, inst, now_ms, get):
    try:
        return update_funding(cache, inst, now_ms, get)
    except RuntimeError as e:
        print(f'资金费率跳过 {inst}: {e}')
        return []


def split(series):
    """Index ranges on the shared timeline: (train_start, train_end, test_end, final_end). Training starts after the warm-up
    (WARMUP hours of bars: 250 bars on 1H data, 1000 on 15m data, the same span of time)."""
    s0 = next(iter(series.values()))
    n = s0.n
    start = min(WARMUP * HOUR // getattr(s0, 'bar_ms', HOUR), n // 10)
    cut = start + int((n - start) * TRAIN_SHARE)
    mid = cut + int((n - start) * TEST_SHARE)
    return start, cut, mid, n


def observe_volatility(series, bars=None):
    """Each generation first reads the market: ATR% versus its usual level, per coin and overall (median), over the last
    24 hours (bars None: 24 bars on 1H data, 96 on 15m data).
    The regime sets how boldly the next generation mutates: calm markets explore less, stormy markets more."""
    if bars is None:
        bars = 24 * HOUR // getattr(next(iter(series.values())), 'bar_ms', HOUR)
    per = {}
    for inst, s in series.items():
        vr = s.vol_ratio()[-bars:]
        per[inst] = round(sum(vr) / len(vr), 3)
    vals = sorted(per.values())
    market = vals[len(vals) // 2]
    regime = 'calm' if market < .85 else 'storm' if market > 1.25 else 'normal'
    rate = {'calm': .15, 'normal': .25, 'storm': .35}[regime]
    return dict(market=market, regime=regime, per_inst=per, mutation_rate=rate,
                label={'calm': '平静', 'normal': '正常', 'storm': '剧烈'}[regime])
