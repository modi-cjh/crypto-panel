#!/usr/bin/env python3
"""STRATEGY EVOLUTION LOG (2026-12-15, user request): one JSON file per live account that the trader updates on every
live run (okx_demo_trader main, not snapshot / dry-run) and that the Grok assistant reviews.

File: <data>/okx_live/strategy_evolution.json (on okx-live-sg /var/lib/modi-okx-live/okx_live/, owner modi-live, 0600).

{
  "schema_version": 1, "created_at": "...Z", "updated_at": "...Z",
  "days": [{"date": "2026-12-15", "day_start": 696.34, "end_equity": 700.1, "pnl_usdt": 3.76, "pnl_pct": 0.54,
            "trades_opened": 1, "trades_closed": 0, "wins": 0, "losses": 0, "win_rate": null,
            "trades": [{"ts", "inst", "side", "model": {order_count, leverage, contribution_ratio},
                        "clamped": {...}, "used": {leverage, contribution_ratio, contracts}}],
            "avg": {"model": {...}, "clamped": {...}, "used": {...}},
            "gate_approved": 1, "gate_rejected": 2,
            "daily_stop": {"fired": false, "at": null, "equity": null, "day_start": null},
            "runs": 3, "closed": false, "updated_at": "...Z"}],
  "current_params": {...live values in effect...},
  "proposals": [{"id": 1, "created_at", "by": "grok", "direction", "change", "rationale",
                 "status": "pending|approved|rejected", "decided_at", "decided_by", "note"}],
  "last_reviewed": {"at", "by", "summary"},
  "changes": [{"date", "at", "by", "summary", "param", "old", "new"}]   append-only parameter-change notes
}

Proposals are only a record: nothing in this program (or the trader) ever applies one. A change the user approves is
applied by hand (env / code), and current_params then shows it after the next run.

CLI:
  strategy_evolution.py show [--json] [--file F]
  strategy_evolution.py review --summary "..." [--by grok]
  strategy_evolution.py propose --change "..." --rationale "..." [--direction "..."] [--by grok]
  strategy_evolution.py decide --id N --status approved|rejected [--note "..."] [--by user]
  strategy_evolution.py seed [--state okx_live/state.json] [--env-file /etc/modi-okx-live/ai-supervisor.env]
  strategy_evolution.py note --date YYYY-MM-DD --summary "..." [--param daily_stop --old 0.20 --new 0.25] [--by user]
  strategy_evolution.py refresh-params [--state ...] [--env-file ...]   (only current_params)
"""
import argparse
import contextlib
import datetime as dt
import json
import os
import sys
from pathlib import Path

SCHEMA_VERSION = 1
FILE_NAME = 'strategy_evolution.json'
DEFAULT_FILE = Path('/var/lib/modi-okx-live/okx_live') / FILE_NAME
STATUSES = ('pending', 'approved', 'rejected')
DAYS_KEEP = 400
TRADES_KEEP = 60
# Non-secret keys seed may read from the env file; anything else in it (the API key) is never read into memory as a value.
ENV_KEYS = ('OKX_AI_GATE', 'OKX_AI_GATE_RISK', 'OKX_AI_GATE_MAX_OPEN', 'OKX_AI_GATE_MAX_SIDE', 'OKX_AI_GATE_MAX_NEW', 'DEEPSEEK_MODEL',
            'OKX_AI_SUPERVISOR')
TZ7 = dt.timezone(dt.timedelta(hours=7))


def iso(t):
    return t.astimezone(dt.timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def now_utc():
    return dt.datetime.now(dt.timezone.utc)


def new_doc(now=None):
    t = iso(now or now_utc())
    return dict(schema_version=SCHEMA_VERSION, created_at=t, updated_at=t, days=[], current_params={}, proposals=[], last_reviewed=None, changes=[])


def load(path):
    """The document, a fresh one when the file does not exist. A corrupt file raises (it is never overwritten)."""
    path = Path(path)
    if not path.exists():
        return new_doc()
    doc = json.loads(path.read_text())
    if not isinstance(doc, dict) or doc.get('schema_version') != SCHEMA_VERSION:
        raise ValueError(f'{path}: unknown schema')
    for k, v in (('days', []), ('proposals', []), ('current_params', {}), ('last_reviewed', None), ('changes', [])):
        doc.setdefault(k, v)
    return doc


def _owner(folder):
    st = os.stat(folder)
    return st.st_uid, st.st_gid


def _fix_owner(path, folder):
    """Run as root (CLI over ssh): give the file to the folder's owner (modi-live), so the trader can keep writing it."""
    if hasattr(os, 'geteuid') and os.geteuid() == 0:
        uid, gid = _owner(folder)
        os.chown(path, uid, gid)


@contextlib.contextmanager
def locked(path):
    import fcntl
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.parent / f'.{path.name}.lock'
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        _fix_owner(lock, path.parent)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def save(path, doc, now=None):
    path = Path(path)
    doc['updated_at'] = iso(now or now_utc())
    tmp = path.parent / f'.{path.name}.tmp{os.getpid()}'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
        f.write('\n')
    _fix_owner(tmp, path.parent)
    os.replace(tmp, path)


def update(path, fn, now=None):
    """load → fn(doc) → atomic save, under a file lock. Returns fn's result."""
    with locked(path):
        doc = load(path)
        out = fn(doc)
        save(path, doc, now)
        return out


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def live_params(gate_cfg=None, paused=None, model=None, env=None):
    """The live values in effect (current_params). gate_cfg = EntryGate.cfg (None = AI gate off)."""
    from ai_supervisor import HARD_DAILY_STOP, SIZING_MAX_LEVERAGE   # = okx_demo_trader.HARD_DAILY_STOP / EVOLVED_MAX_LEVERAGE
    on = gate_cfg is not None
    out = dict(daily_stop=HARD_DAILY_STOP, daily_stop_rule=f'equity <= day_start x {1 - HARD_DAILY_STOP:.2f} -> no new orders for the rest of the UTC+7 day',
               ai_gate=on, sizing='deepseek' if on else 'code', margin_mode='cross', leverage_max=SIZING_MAX_LEVERAGE,
               leverage_rule='1..min(20, OKX per-coin max)', paused=paused)
    if on:
        out.update(risk_cap=gate_cfg.get('risk'), max_open=gate_cfg.get('max_open'), max_side=gate_cfg.get('max_side'),
                   max_new=gate_cfg.get('max_new'), model=model)
    else:
        out.update(risk_range=[.05, .10], max_trade_risk=.10)
    return out


def day_entry(doc, day, day_start=None, now=None):
    """Today's row (created on rollover; earlier rows are marked closed)."""
    for d in doc['days']:
        if d.get('date') == day:
            if d.get('day_start') is None and day_start is not None:
                d['day_start'] = round(float(day_start), 4)
            return d
    for d in doc['days']:
        d['closed'] = True
    d = dict(date=day, day_start=round(float(day_start), 4) if day_start is not None else None, end_equity=None, pnl_usdt=None,
             pnl_pct=None, trades_opened=0, trades_closed=0, wins=0, losses=0, win_rate=None, trades=[], avg=None,
             gate_approved=0, gate_rejected=0, daily_stop=dict(fired=False, at=None, equity=None, day_start=None), runs=0,
             closed=False, updated_at=iso(now or now_utc()))
    doc['days'].append(d)
    doc['days'].sort(key=lambda x: x.get('date') or '')
    del doc['days'][:-DAYS_KEEP]
    return d


def _avg(rows, part):
    out = {}
    for k in ('order_count', 'leverage', 'contribution_ratio'):
        xs = [_num((r.get(part) or {}).get(k)) for r in rows]
        xs = [x for x in xs if x is not None]
        out[k] = round(sum(xs) / len(xs), 6) if xs else None
    return out


def apply_run(doc, day, now, equity, day_start, actions, halted=None, gate_stats=None, params=None):
    if not day:
        day = (now.astimezone(TZ7)).strftime('%Y-%m-%d')
    d = day_entry(doc, day, day_start, now)
    d['runs'] = d.get('runs', 0) + 1
    if _num(equity) is not None:
        d['end_equity'] = round(float(equity), 4)
    if d.get('day_start') and d.get('end_equity') is not None:
        d['pnl_usdt'] = round(d['end_equity'] - d['day_start'], 4)
        d['pnl_pct'] = round(d['pnl_usdt'] / d['day_start'] * 100, 4)
    for a in actions or ():
        kind = a.get('action')
        if a.get('dry_run'):
            continue
        if kind == 'open':
            d['trades_opened'] += 1
            if a.get('ai_sizing_model') is not None or a.get('ai_sizing_clamped') is not None:
                d['trades'].append(dict(ts=a.get('ts'), inst=a.get('inst'), side=a.get('side'), model=a.get('ai_sizing_model'),
                                        clamped=a.get('ai_sizing_clamped'), used=a.get('ai_used'),
                                        risk_usdt=a.get('risk_usdt'), confidence=a.get('ai_confidence')))
        elif kind in ('close', 'closed_on_exchange'):
            d['trades_closed'] += 1
            pnl = _num(a.get('pnl'))
            if pnl is not None:
                d['wins' if pnl > 0 else 'losses'] += 1
        elif kind == 'daily_halt' and not d['daily_stop']['fired']:
            d['daily_stop'] = dict(fired=True, at=a.get('ts'), equity=a.get('equity'), day_start=a.get('day_start'), limit=_limit(params) or (doc.get('current_params') or {}).get('daily_stop'))
    if halted and not d['daily_stop']['fired']:
        d['daily_stop'] = dict(fired=True, at=iso(now), equity=_num(equity), day_start=_num(day_start), limit=_limit(params) or (doc.get('current_params') or {}).get('daily_stop'))
    n = d['wins'] + d['losses']
    d['win_rate'] = round(d['wins'] / n, 4) if n else None
    del d['trades'][:-TRADES_KEEP]
    d['avg'] = dict(model=_avg(d['trades'], 'model'), clamped=_avg(d['trades'], 'clamped'), used=_avg(d['trades'], 'used')) if d['trades'] else None
    if gate_stats:
        d['gate_approved'] += int(gate_stats.get('approved') or 0)
        d['gate_rejected'] += int(gate_stats.get('rejected') or 0)
    d['updated_at'] = iso(now)
    if params is not None:
        doc['current_params'] = dict(params, updated_at=iso(now))
    return d


def record_run(path, day, now, equity, day_start, actions, halted=None, gate_stats=None, params=None):
    """Called by the trader after each live run (state already saved)."""
    return update(path, lambda doc: apply_run(doc, day, now, equity, day_start, actions, halted, gate_stats, params), now)


def _limit(params):
    return (params or {}).get('daily_stop')


def add_change(doc, date, summary, by='user', now=None, **fields):
    """Append-only parameter-change note (changes[]); existing days[] are never rewritten."""
    summary = ' '.join(str(summary or '').split())
    if not date or not summary:
        raise ValueError('date and summary are required')
    row = dict(date=date, at=iso(now or now_utc()), by=by, summary=summary[:600], **fields)
    doc.setdefault('changes', []).append(row)
    return row


def refresh_params(doc, params, now=None):
    """Only current_params (going forward)."""
    doc['current_params'] = dict(params, updated_at=iso(now or now_utc()))
    return doc['current_params']


def add_proposal(doc, change, rationale, direction=None, by='grok', now=None):
    change, rationale = ' '.join(str(change or '').split()), ' '.join(str(rationale or '').split())
    if not change or not rationale:
        raise ValueError('change and rationale are required')
    pid = max([p.get('id', 0) for p in doc['proposals']] or [0]) + 1
    doc['proposals'].append(dict(id=pid, created_at=iso(now or now_utc()), by=by, direction=direction, change=change[:600],
                                 rationale=rationale[:1200], status='pending', decided_at=None, decided_by=None, note=None))
    return pid


def decide(doc, pid, status, by='user', note=None, now=None):
    """Records the user's decision only. Nothing is applied automatically."""
    if status not in ('approved', 'rejected'):
        raise ValueError('status must be approved or rejected')
    for p in doc['proposals']:
        if p.get('id') == pid:
            p.update(status=status, decided_at=iso(now or now_utc()), decided_by=by, note=note)
            return p
    raise KeyError(f'proposal {pid} not found')


def set_review(doc, summary, by='grok', now=None):
    summary = ' '.join(str(summary or '').split())
    if not summary:
        raise ValueError('summary is required')
    doc['last_reviewed'] = dict(at=iso(now or now_utc()), by=by, summary=summary[:2000])
    return doc['last_reviewed']


def read_env(path, keys=ENV_KEYS):
    """Only the whitelisted, non-secret keys of an env file."""
    out = {}
    try:
        lines = Path(path).read_text().splitlines()
    except OSError:
        return out
    for line in lines:
        k, sep, v = line.strip().partition('=')
        if sep and k.strip() in keys:
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def seed(doc, state, env, now=None):
    now = now or now_utc()
    gate = None
    if env.get('OKX_AI_GATE', '').strip() == '1':
        from ai_supervisor import gate_settings
        gate = gate_settings(env)
    day = state.get('day') or now.astimezone(TZ7).strftime('%Y-%m-%d')
    d = day_entry(doc, day, state.get('day_start'), now)
    doc['current_params'] = dict(live_params(gate, paused=state.get('paused'), model=env.get('DEEPSEEK_MODEL')), updated_at=iso(now))
    return d


def show_text(doc):
    lines = [f"策略进化日志 · schema {doc.get('schema_version')} · 更新 {doc.get('updated_at')}"]
    cp = doc.get('current_params') or {}
    if cp:
        lines.append('当前参数：' + ', '.join(f'{k}={v}' for k, v in cp.items() if k not in ('daily_stop_rule', 'leverage_rule')))
    for d in doc.get('days', [])[-7:]:
        stop = d.get('daily_stop') or {}
        lines.append(f"{d.get('date')} 开盘 {d.get('day_start')} → {d.get('end_equity')} · 盈亏 {d.get('pnl_usdt')} U ({d.get('pnl_pct')}%) · "
                     f"开 {d.get('trades_opened')} / 平 {d.get('trades_closed')} · 胜率 {d.get('win_rate')} · 审批 {d.get('gate_approved')}✓/{d.get('gate_rejected')}✗"
                     + (f" · 日亏硬停{'（' + format(stop['limit'], '.0%') + '）' if stop.get('limit') else ''} {stop.get('at')} 权益 {stop.get('equity')}" if stop.get('fired') else ''))
    pend = [p for p in doc.get('proposals', []) if p.get('status') == 'pending']
    lines.append(f"建议：{len(doc.get('proposals', []))} 条（待定 {len(pend)}）")
    for p in doc.get('proposals', [])[-5:]:
        lines.append(f"  #{p['id']} [{p['status']}] {p.get('change')} — {p.get('rationale')}")
    for c in doc.get('changes', [])[-5:]:
        lines.append(f"变更 {c.get('date')}：{c.get('summary')}")
    lr = doc.get('last_reviewed')
    lines.append(f"上次复盘：{lr['at']} {lr['by']}：{lr['summary']}" if lr else '上次复盘：无')
    return '\n'.join(lines)


def main(argv=None):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    ap = argparse.ArgumentParser(description='策略进化日志（只记录；建议永远不会自动生效）')
    ap.add_argument('--file', type=Path, default=DEFAULT_FILE)
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('show'); s.add_argument('--json', action='store_true')
    s = sub.add_parser('review'); s.add_argument('--summary', required=True); s.add_argument('--by', default='grok')
    s = sub.add_parser('propose'); s.add_argument('--change', required=True); s.add_argument('--rationale', required=True)
    s.add_argument('--direction'); s.add_argument('--by', default='grok')
    s = sub.add_parser('decide'); s.add_argument('--id', type=int, required=True); s.add_argument('--status', required=True, choices=('approved', 'rejected'))
    s.add_argument('--note'); s.add_argument('--by', default='user')
    s = sub.add_parser('note'); s.add_argument('--date', required=True); s.add_argument('--summary', required=True)
    s.add_argument('--by', default='user'); s.add_argument('--param'); s.add_argument('--old'); s.add_argument('--new')
    s = sub.add_parser('refresh-params'); s.add_argument('--state', type=Path); s.add_argument('--env-file', type=Path, default=Path('/etc/modi-okx-live/ai-supervisor.env'))
    s = sub.add_parser('seed'); s.add_argument('--state', type=Path); s.add_argument('--env-file', type=Path, default=Path('/etc/modi-okx-live/ai-supervisor.env'))
    args = ap.parse_args(argv)
    if args.cmd == 'show':
        doc = load(args.file)
        print(json.dumps(doc, ensure_ascii=False, indent=1) if args.json else show_text(doc))
        return 0
    if args.cmd == 'review':
        out = update(args.file, lambda doc: set_review(doc, args.summary, args.by))
    elif args.cmd == 'propose':
        out = dict(id=update(args.file, lambda doc: add_proposal(doc, args.change, args.rationale, args.direction, args.by)), status='pending')
    elif args.cmd == 'decide':
        out = update(args.file, lambda doc: decide(doc, args.id, args.status, args.by, args.note))
        out = dict(out, applied=False, notice='只记录决定，不会自动修改任何交易参数')
    elif args.cmd == 'note':
        extra = {k: v for k, v in (('param', args.param), ('old', args.old), ('new', args.new)) if v is not None}
        out = update(args.file, lambda doc: add_change(doc, args.date, args.summary, args.by, **extra))
    elif args.cmd == 'refresh-params':
        state = json.loads((args.state or args.file.parent / 'state.json').read_text())
        env = read_env(args.env_file)
        def fn(doc):
            gate = None
            if env.get('OKX_AI_GATE', '').strip() == '1':
                from ai_supervisor import gate_settings
                gate = gate_settings(env)
            return refresh_params(doc, live_params(gate, paused=state.get('paused'), model=env.get('DEEPSEEK_MODEL')))
        out = update(args.file, fn)
    else:
        state = json.loads((args.state or args.file.parent / 'state.json').read_text())
        out = update(args.file, lambda doc: seed(doc, state, read_env(args.env_file)))
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
