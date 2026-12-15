#!/usr/bin/env python3
"""AI 节点状态 for the live dashboard (live server side, standard library only).

Two analysis nodes are reported, each green (ok) or red with a short reason:

  deepseek  DeepSeek V4 Flash via OpenRouter, used by the AI entry gate / supervisor (tools/ai_supervisor.py).
            One GET {DEEPSEEK_BASE_URL or https://openrouter.ai/api/v1}/key (Authorization: Bearer $DEEPSEEK_API_KEY)
            tells whether the key is valid (+ limit / limit_remaining / usage when OpenRouter reports them), and the tail
            of okx_live/ai_supervisor/journal.jsonl tells when the model was last called and whether that call failed.
            Green = key valid AND (no call yet, or the latest call has no error).
  grok      the Grok agent (no API): it reports itself with tools/grok_status.py, which writes okx_live/grok_status.json.
            Green = last_delivery_at within 24 h AND web_ok.

Files (in <data>/okx_live/): ai_status.json (written by `refresh`), grok_status.json (written by grok_status.py).
Neither the key nor the key's label is ever stored, printed or published; public_view() is the whitelist used by
tools/live_sync.py (snapshot.json) and tools/live_readapi.py (/live.json), behind the same secret check.

Usage (live server, as modi-live; systemd okx-ai-status.timer runs `refresh` hourly at :55):
  python3 tools/ai_status.py --data /var/lib/modi-okx-live refresh     # key check + journal + heartbeat → ai_status.json
  python3 tools/ai_status.py --data /var/lib/modi-okx-live show        # public view of the saved file (no network)
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import live_sync as ls  # noqa: E402  (number / stamp / secret check, shared with the public files)

OPENROUTER_BASE = 'https://openrouter.ai/api/v1'
KEY_TIMEOUT = 10                 # seconds for the key check
JOURNAL_TAIL = 500               # lines of journal.jsonl read
GROK_FRESH_H = 24                # a Grok delivery older than this = red
TEXT_MAX = 120                   # public one-liners
ERROR_MAX = 60
CALL_KINDS = ('gate', 'check', 'review')
NO_KEY = '未配置 DeepSeek 密钥'   # = ai_supervisor.NO_KEY: a journal row with this error made no model call
STATUS_FILE, GROK_FILE = 'ai_status.json', 'grok_status.json'
CONTROL_RE = re.compile(r'[\x00-\x1f\x7f-\x9f​-‏ -‮⁦-⁩﻿]')
ACTIONS_ZH = {'none': '无需干预', 'notify': '提醒', 'pause_entries': '暂停开新仓', 'reduce_risk': '降低风险'}


def now_utc():
    return dt.datetime.now(dt.timezone.utc)


def iso(t):
    return t.astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def parse_ts(value):
    if not isinstance(value, str):
        return None
    try:
        t = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def clean_text(value, limit=TEXT_MAX):
    """Single line, no control / bidi characters, at most `limit` characters; anything key-shaped becomes '…'."""
    if not isinstance(value, str):
        return None
    text = ' '.join(CONTROL_RE.sub(' ', value).split())
    text = ls.UUID_RE.sub('…', text)
    text = ls.TOKEN_RE.sub(lambda m: m.group() if ls.HARMLESS_RE.match(m.group()) else '…', text)
    text = text[:limit]
    key = os.environ.get('DEEPSEEK_API_KEY', '').strip()
    if not text or ls.secret_problems(text) or (len(key) >= 6 and key in text):
        return None
    return text


def write_private(path, obj):
    """Atomic 0600 JSON write (tmp + os.replace). Run as root, the file is given to the owner of its directory
    (modi-live on the server) so the services can still read and replace it."""
    path = Path(path)
    st = path.parent.stat()
    fd, tmp = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        if hasattr(os, 'geteuid') and os.geteuid() == 0:
            os.fchown(fd, st.st_uid, st.st_gid)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_json(path):
    try:
        v = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return v if isinstance(v, dict) else None


# ---- node 1: DeepSeek via OpenRouter ----------------------------------------------------------------------------------
def http_get(url, headers, timeout):
    """(status, body bytes). HTTP errors are returned as a status; network failures raise."""
    req = urllib.request.Request(url, headers=headers, method='GET')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(200_000)
    except urllib.error.HTTPError as e:
        return e.code, b''


def key_check(env=None, http=http_get, clock=time.monotonic):
    """{ok, http, latency_s, limit, limit_remaining, usage, error}. Never raises; the key is only in the header."""
    env = os.environ if env is None else env
    key = str(env.get('DEEPSEEK_API_KEY') or '').strip()
    if not key:
        return dict(ok=False, http=None, latency_s=None, error=NO_KEY)
    base = str(env.get('DEEPSEEK_BASE_URL') or '').strip() or OPENROUTER_BASE
    start = clock()
    try:
        code, body = http(base.rstrip('/') + '/key', {'Authorization': 'Bearer ' + key, 'Accept': 'application/json'}, KEY_TIMEOUT)
    except Exception as e:                     # noqa: BLE001 — timeout, DNS, TLS: red with the exception type only
        return dict(ok=False, http=None, latency_s=round(clock() - start, 3), error=f'接口连不上：{type(e).__name__}')
    latency = round(clock() - start, 3)
    out = dict(ok=code == 200, http=code, latency_s=latency, error=None if code == 200 else f'密钥检查失败：HTTP {code}')
    if code == 200:
        try:
            data = json.loads(body.decode('utf-8')).get('data') or {}
        except (ValueError, AttributeError, UnicodeDecodeError):
            data = {}
        if isinstance(data, dict):             # label / name are never kept (they may identify the key)
            for k in ('limit', 'limit_remaining', 'usage'):
                out[k] = ls.number(data.get(k), 8)
    return out


def read_tail(path, lines=JOURNAL_TAIL):
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            raw = deque(f, maxlen=lines)
    except OSError:
        return []
    rows = []
    for line in raw:
        try:
            r = json.loads(line)
        except ValueError:
            continue                           # a half-written last line is skipped
        if isinstance(r, dict):
            rows.append(r)
    return rows


def model_called(row):
    return row.get('kind') in CALL_KINDS and row.get('model_called') is not False and row.get('error') != NO_KEY


def side_zh(v):
    return '多' if v in (1, 'long', 'buy') else '空' if v in (-1, 'short', 'sell') else ''


def coin(inst):
    return inst.split('-')[0] if isinstance(inst, str) and ls.INST_RE.match(inst) else ''


def row_line(r):
    """One Chinese line for the latest gate / check / review row."""
    kind, err = r.get('kind'), clean_text(r.get('error'), ERROR_MAX)
    if kind == 'gate':
        what = ' '.join(x for x in (coin(r.get('inst')), side_zh(r.get('side'))) if x)
        if err:
            return f'最近审批出错：{what + " · " if what else ""}{err}'
        verdict = '批准' if r.get('approved') else '拒绝'
        tail = f' · 信心 {int(r["confidence"])}' if isinstance(r.get('confidence'), (int, float)) and not isinstance(r.get('confidence'), bool) \
            else ' · 盘中异动，未调用模型' if r.get('model_called') is False else ''
        return f'最近审批：{verdict} {what}{tail}'.replace('  ', ' ')
    if kind == 'check':
        if err:
            return f'最近监督出错：{err}'
        d = r.get('decision') if isinstance(r.get('decision'), dict) else {}
        action = ACTIONS_ZH.get(d.get('action'), '无需干预')
        summary = clean_text(d.get('summary_zh'), 60)
        return f'最近监督：{action}' + (f' · {summary}' if summary else '')
    if kind == 'review':
        return f'最近复盘出错：{err}' if err else '最近复盘：已完成'
    return '暂无调用'


def journal_view(folder):
    """last_call_at / last_ok_at / last_error / call_latency_s / line from the journal tail (rows in file order)."""
    rows = [r for r in read_tail(Path(folder) / 'journal.jsonl') if ls.stamp(r.get('ts'))]
    calls = [r for r in rows if model_called(r)]
    shown = [r for r in rows if r.get('kind') in CALL_KINDS]
    last = calls[-1] if calls else None
    ok = next((r for r in reversed(calls) if not r.get('error')), None)
    latency = None
    if last is not None:
        for k in ('latency_s', 'latency'):
            latency = ls.number(last.get(k), 4)
            if latency is not None:
                break
    return dict(calls=len(calls), last_call_at=last['ts'] if last else None, last_ok_at=ok['ts'] if ok else None,
                last_error=clean_text(last.get('error'), ERROR_MAX) if last and last.get('error') else None,
                last_error_at=last['ts'] if last and last.get('error') else None,
                call_latency_s=latency, line=row_line(shown[-1]) if shown else '暂无调用')


def deepseek_status(data_dir, env=None, http=http_get, clock=time.monotonic):
    key = key_check(env, http, clock)
    try:
        j = journal_view(Path(data_dir) / 'okx_live' / 'ai_supervisor')
    except Exception as e:                     # noqa: BLE001
        j = dict(calls=0, line='调用记录读取失败', last_error=f'调用记录读取失败：{type(e).__name__}')
    ok = bool(key.get('ok')) and not j.get('last_error')
    reason = None if ok else key.get('error') or (f'最近调用出错：{j["last_error"]}' if j.get('last_error') else None)
    return dict(ok=ok, reason=reason, key_ok=bool(key.get('ok')), key_http=key.get('http'), key_latency_s=key.get('latency_s'),
                limit=key.get('limit'), limit_remaining=key.get('limit_remaining'), usage=key.get('usage'), **j)


# ---- node 2: Grok heartbeat -------------------------------------------------------------------------------------------
# The Grok agent is the live intelligence (news sentiment, signal review, strategy-evolution review / proposals). It has
# no API, so every real analysis delivery is recorded with tools/grok_status.py: the heartbeat IS the delivery log.
GROK_KINDS = {'news': '新闻情绪', 'web': '联网分析', 'signal_review': '信号复核', 'evolution': '策略进化', 'latency': '开仓延迟实测', 'other': '其他'}
GROK_MOODS = ('bearish', 'bullish', 'neutral', 'warning', 'info')
POINTS_MAX, POINT_MAX = 5, 80     # key points per delivery (daily news summary)
PINS_MAX = 10                    # server-side pins (grok_status.py pin)
GROK_HISTORY_MAX = 20            # kept in grok_status.json
GROK_HISTORY_PUBLIC = 10         # shown on the dashboard (Grok drawer tab)
EVOLUTION_FILE = 'strategy_evolution.json'
REVIEW_MAX = 600                 # the daily AI review summary (+ findings) shown on the 策略进化 page
ID_RE = re.compile(r'^[a-f0-9]{6,16}$')


def delivery_row(r):
    """One whitelisted history entry {id, kind, delivered_at, summary, mood}, or None."""
    if not isinstance(r, dict):
        return None
    at, summary = ls.stamp(r.get('delivered_at')), clean_text(r.get('summary'))
    rid = r.get('id') if isinstance(r.get('id'), str) and ID_RE.match(r['id']) else None
    if not at or not summary or not rid:
        return None
    pts = [x for x in (clean_text(p, POINT_MAX) for p in (r.get('points') or [])[:POINTS_MAX] if isinstance(r.get('points'), list)) if x]
    return ls.clean(dict(id=rid, kind=r.get('kind') if r.get('kind') in GROK_KINDS else 'other', delivered_at=at, summary=summary,
                         mood=r.get('mood') if r.get('mood') in GROK_MOODS else None, points=pts or None))


def pin_row(r):
    """Server-side pin (Grok pins an item for the user): {id, at, ref (a delivery id) | note}, or None."""
    if not isinstance(r, dict):
        return None
    pid = r.get('id') if isinstance(r.get('id'), str) and ID_RE.match(r['id']) else None
    ref = r.get('ref') if isinstance(r.get('ref'), str) and ID_RE.match(r['ref']) else None
    note = clean_text(r.get('note'))
    if not pid or not ls.stamp(r.get('at')) or not (ref or note):
        return None
    return ls.clean(dict(id=pid, at=ls.stamp(r.get('at')), ref=ref, note=note))


def pin_rows(doc):
    return [x for x in (pin_row(r) for r in (doc.get('pins') or [] if isinstance(doc, dict) else [])[:PINS_MAX]) if x]


def history_rows(doc, limit=GROK_HISTORY_MAX):
    rows = [x for x in (delivery_row(r) for r in (doc.get('history') or [] if isinstance(doc, dict) else [])) if x]
    rows.sort(key=lambda r: r['delivered_at'], reverse=True)
    return rows[:limit]


def evolution_view(doc):
    """strategy_evolution.json (tools/strategy_evolution.py) → {last_reviewed_at, by, summary, pending_proposals}, or None."""
    if not isinstance(doc, dict):
        return None
    lr = doc.get('last_reviewed') if isinstance(doc.get('last_reviewed'), dict) else {}
    props = doc.get('proposals') if isinstance(doc.get('proposals'), list) else []
    out = ls.clean(dict(last_reviewed_at=ls.stamp(lr.get('at')), last_reviewed_by=clean_text(lr.get('by'), 60),
                        last_reviewed_summary=clean_text(lr.get('summary'), REVIEW_MAX),
                        pending_proposals=sum(1 for x in props if isinstance(x, dict) and x.get('status') == 'pending')))
    if out:
        # Daily AI review (tools/strategy_review_ai.py): findings + the pending proposals, for the 策略进化 page.
        fnd = [x for x in (clean_text(f, 200) for f in (lr.get('findings') or [])[:6] if isinstance(lr.get('findings'), list)) if x]
        out.update(ls.clean(dict(last_reviewed_model=clean_text(lr.get('model'), 60), last_reviewed_day=clean_text(lr.get('day'), 10),
                                 last_reviewed_findings=fnd or None)))
        rows = []
        for x in props:
            if not isinstance(x, dict) or x.get('status') != 'pending':
                continue
            pid = x.get('id')
            row = ls.clean(dict(id=pid if isinstance(pid, int) and not isinstance(pid, bool) else None, created_at=ls.stamp(x.get('created_at')),
                                by=clean_text(x.get('by'), 60), change=clean_text(x.get('change'), 300),
                                rationale=clean_text(x.get('rationale'), 600), param=clean_text(x.get('param'), 30),
                                current=x.get('current') if isinstance(x.get('current'), (int, float)) and not isinstance(x.get('current'), bool) else None,
                                proposed=x.get('proposed') if isinstance(x.get('proposed'), (int, float)) and not isinstance(x.get('proposed'), bool) else None,
                                expected_effect=clean_text(x.get('expected_effect'), 300)))
            if row.get('change'):
                rows.append(row)
        if rows:
            out['proposals'] = rows[-10:]
        out = ls.clean(out)
    return out or None


def grok_view(doc, now, evolution=None):
    evo = evolution_view(evolution)
    if not isinstance(doc, dict):
        return ls.clean(dict(ok=False, reason='暂无心跳（grok_status.json 不存在）', summary=None, web_ok=None,
                             last_delivery_at=None, checked_at=None, evolution=evo))
    hist = history_rows(doc)
    delivered = ls.stamp(doc.get('last_delivery_at'))
    if hist and (not delivered or hist[0]['delivered_at'] > delivered):
        delivered = hist[0]['delivered_at']
    web_ok = doc.get('web_ok') if isinstance(doc.get('web_ok'), bool) else None
    t = parse_ts(delivered)
    age_h = (now - t).total_seconds() / 3600 if t else None
    fresh = age_h is not None and -0.1 <= age_h <= GROK_FRESH_H
    ok = fresh and web_ok is True
    reason = None if ok else '没有交付记录' if t is None else f'超过 {GROK_FRESH_H} 小时未交付' if not fresh else '联网检查未通过'
    latest = hist[0] if hist and hist[0]['delivered_at'] == delivered else None
    return ls.clean(dict(ok=ok, reason=reason, summary=latest['summary'] if latest else clean_text(doc.get('summary')), web_ok=web_ok,
                         last_delivery_at=delivered, checked_at=ls.stamp(doc.get('checked_at')),
                         kind=latest['kind'] if latest else (doc.get('kind') if doc.get('kind') in GROK_KINDS else None),
                         mood=latest.get('mood') if latest else (doc.get('mood') if doc.get('mood') in GROK_MOODS else None),
                         id=latest['id'] if latest else None, history=hist or None, evolution=evo, pins=pin_rows(doc) or None))


# ---- refresh / public view --------------------------------------------------------------------------------------------
def refresh(data_dir, env=None, now=None, http=http_get, clock=time.monotonic):
    """Check both nodes, write <data>/okx_live/ai_status.json and return the document. Never raises."""
    now = now or now_utc()
    live = Path(data_dir) / 'okx_live'
    try:
        ds = deepseek_status(data_dir, env, http, clock)
    except Exception as e:                     # noqa: BLE001
        ds = dict(ok=False, reason=f'检查失败：{type(e).__name__}', line='暂无调用')
    try:
        gk = grok_view(read_json(live / GROK_FILE), now, read_json(live / EVOLUTION_FILE))
    except Exception as e:                     # noqa: BLE001
        gk = dict(ok=False, reason=f'检查失败：{type(e).__name__}')
    doc = dict(schema_version=1, checked_at=iso(now), deepseek=ds, grok=gk)
    try:
        live.mkdir(parents=True, exist_ok=True)
        write_private(live / STATUS_FILE, doc)
    except Exception as e:                     # noqa: BLE001 — the returned status still reaches summary.json
        doc['write_error'] = type(e).__name__
    return doc


def _bool(v):
    return v if isinstance(v, bool) else None


def _count(v):
    x = ls.number(v)
    return int(x) if x is not None and 0 <= x < 1e9 else None


def _secs(v):
    x = ls.number(v, 4)
    return x if x is not None and 0 <= x < 3600 else None


def _money(v):
    x = ls.number(v, 8)
    return round(x, 6) if x is not None and abs(x) < 1e9 else None


def public_view(doc, grok=None, now=None, evolution=None):
    """Whitelisted copy for snapshot.json / live.json, or None. `grok` = a fresher grok_status.json (live_readapi reads it
    every minute); its colour is then recomputed against `now`."""
    if not isinstance(doc, dict) and not isinstance(grok, dict):
        return None
    doc = doc if isinstance(doc, dict) else {}
    ds = doc.get('deepseek') if isinstance(doc.get('deepseek'), dict) else None
    gk = doc.get('grok') if isinstance(doc.get('grok'), dict) else None
    if isinstance(grok, dict):
        gk = grok_view(grok, now or now_utc(), evolution)
    out = {'checked_at': ls.stamp(doc.get('checked_at'))}
    if ds is not None:
        http = ls.number(ds.get('key_http'))
        out['deepseek'] = ls.clean({
            'ok': bool(ds.get('ok')), 'reason': clean_text(ds.get('reason'), ERROR_MAX),
            'key_ok': _bool(ds.get('key_ok')), 'key_http': int(http) if http is not None and 100 <= http < 600 else None,
            'key_latency_s': _secs(ds.get('key_latency_s')), 'call_latency_s': _secs(ds.get('call_latency_s')),
            'limit': _money(ds.get('limit')), 'limit_remaining': _money(ds.get('limit_remaining')), 'usage': _money(ds.get('usage')),
            'calls': _count(ds.get('calls')), 'last_call_at': ls.stamp(ds.get('last_call_at')),
            'last_ok_at': ls.stamp(ds.get('last_ok_at')), 'last_error': clean_text(ds.get('last_error'), ERROR_MAX),
            'last_error_at': ls.stamp(ds.get('last_error_at')), 'line': clean_text(ds.get('line')),
        })
    if gk is not None:
        out['grok'] = ls.clean({
            'ok': bool(gk.get('ok')), 'reason': clean_text(gk.get('reason'), ERROR_MAX), 'summary': clean_text(gk.get('summary')),
            'web_ok': _bool(gk.get('web_ok')), 'last_delivery_at': ls.stamp(gk.get('last_delivery_at')),
            'checked_at': ls.stamp(gk.get('checked_at')),
            'kind': gk.get('kind') if gk.get('kind') in GROK_KINDS else None,
            'mood': gk.get('mood') if gk.get('mood') in GROK_MOODS else None,
            'id': gk.get('id') if isinstance(gk.get('id'), str) and ID_RE.match(gk['id']) else None,
            'history': [x for x in (delivery_row(r) for r in (gk.get('history') or [])[:GROK_HISTORY_PUBLIC]) if x] or None,
            'evolution': evolution_view_public(gk.get('evolution')),
            'pins': pin_rows(gk) or None,
        })
    out = ls.clean(out)
    return out if 'deepseek' in out or 'grok' in out else None


def evolution_view_public(e):
    if not isinstance(e, dict):
        return None
    n = _count(e.get('pending_proposals'))
    out = ls.clean(dict(last_reviewed_at=ls.stamp(e.get('last_reviewed_at')), last_reviewed_by=clean_text(e.get('last_reviewed_by'), 60),
                        last_reviewed_summary=clean_text(e.get('last_reviewed_summary'), REVIEW_MAX), pending_proposals=n))
    if out:
        fnd = e.get('last_reviewed_findings')
        out.update(ls.clean(dict(last_reviewed_model=clean_text(e.get('last_reviewed_model'), 60),
                                 last_reviewed_day=clean_text(e.get('last_reviewed_day'), 10),
                                 last_reviewed_findings=[x for x in (clean_text(f, 200) for f in fnd[:6]) if x] or None
                                 if isinstance(fnd, list) else None)))
        rows = []
        for x in (e.get('proposals') or [])[:10] if isinstance(e.get('proposals'), list) else []:
            if not isinstance(x, dict) or not clean_text(x.get('change'), 300):
                continue
            num = lambda v: v if isinstance(v, (int, float)) and not isinstance(v, bool) else None
            rows.append(ls.clean(dict(id=x.get('id') if isinstance(x.get('id'), int) and not isinstance(x.get('id'), bool) else None,
                                      created_at=ls.stamp(x.get('created_at')), by=clean_text(x.get('by'), 60),
                                      change=clean_text(x.get('change'), 300), rationale=clean_text(x.get('rationale'), 600),
                                      param=clean_text(x.get('param'), 30), current=num(x.get('current')), proposed=num(x.get('proposed')),
                                      expected_effect=clean_text(x.get('expected_effect'), 300))))
        if rows:
            out['proposals'] = rows
        out = ls.clean(out)
    return out or None


def fresh_view(live_dir, fallback=None, now=None):
    """live_readapi: ai_status.json + grok_status.json from okx_live/ (files only, no network), else `fallback`
    (summary['ai_status']). Never raises."""
    try:
        live_dir = Path(live_dir)
        doc, grok = read_json(live_dir / STATUS_FILE), read_json(live_dir / GROK_FILE)
        if doc is None and grok is None:
            return public_view(fallback, now=now) if isinstance(fallback, dict) else None
        if doc is None and isinstance(fallback, dict):
            doc = fallback
        return public_view(doc, grok=grok, now=now, evolution=read_json(live_dir / EVOLUTION_FILE) if grok is not None else None)
    except Exception:                          # noqa: BLE001 — the account view must not depend on this panel
        return None


def main(argv=None):
    ap = argparse.ArgumentParser(description='AI 节点状态（DeepSeek 密钥 / 调用记录 + Grok 心跳），写 okx_live/ai_status.json')
    ap.add_argument('--data', required=True, type=Path, help='跟单数据目录（与 okx_demo_trader --data 相同）')
    ap.add_argument('command', choices=('refresh', 'show'), nargs='?', default='show')
    args = ap.parse_args(argv)
    if args.command == 'refresh':
        out = public_view(refresh(args.data))
    else:
        out = fresh_view(args.data / 'okx_live')
    text = json.dumps(out, ensure_ascii=False, indent=1)
    if ls.secret_problems(text):
        text = json.dumps(dict(error='输出未通过密钥检查，已隐藏'), ensure_ascii=False)
    print(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
