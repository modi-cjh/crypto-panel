#!/usr/bin/env python3
"""Grok agent delivery log / heartbeat for the AI 节点状态 panel and the MODI mascot (standard library only).

The Grok agent is the live intelligence of the trading team (news sentiment, signal review, strategy-evolution review
and proposals). It has no API the server could call, so it records each real analysis delivery itself; the heartbeat
on the dashboard therefore comes from actual deliveries:

  python3 tools/grok_status.py --data /var/lib/modi-okx-live set --summary "最新新闻情绪：中性" --web-ok 1 \
      [--kind news|web|signal_review|evolution|latency|other] [--point "要点" …] [--delivered-at 2026-12-15T06:41:00+07:00] \
      [--mood bearish|bullish|neutral|warning|info]
  python3 tools/grok_status.py --data /var/lib/modi-okx-live pin --ref <交付 id> | --note "文字"
  python3 tools/grok_status.py --data /var/lib/modi-okx-live unpin --id <置顶 id 或交付 id>
  python3 tools/grok_status.py --data /var/lib/modi-okx-live show

`set` writes <data>/okx_live/grok_status.json = {last_delivery_at, summary, kind, mood, web_ok, checked_at,
history: [{id, kind, delivered_at, summary, mood}, … newest first, at most 20]} atomically (tmp + os.replace), mode
0600; run as root, the file is chowned to the owner of okx_live/ (modi-live) so the services can read it.
--kind / --delivered-at / --mood are optional (old calls and old files keep working; kind defaults to other).
--delivered-at accepts Z or an offset (+07:00), is stored in UTC and may not be more than 5 minutes in the future.
The same delivery (same time + kind + summary) is recorded once. `--delivered 0` only records a check
(checked_at / web_ok) and adds no delivery. The summary is cleaned (one line, at most 120 characters, nothing key-shaped).
The panel is green when the latest delivery is within 24 h and web_ok is true (tools/ai_status.py grok_view).
"""
import argparse
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ai_status as ai  # noqa: E402

FLAG = {'1': True, 'true': True, 'yes': True, '0': False, 'false': False, 'no': False}
FUTURE_SLACK = dt.timedelta(minutes=5)


def flag(value):
    v = str(value).strip().lower()
    if v not in FLAG:
        raise argparse.ArgumentTypeError('只能是 1 / 0')
    return FLAG[v]


def when(value):
    t = ai.parse_ts(str(value).strip())
    if t is None:
        raise argparse.ArgumentTypeError('时间格式应为 ISO，例如 2026-12-15T06:41:00+07:00 或 2026-12-14T23:41:00Z')
    return t


def delivery_id(at, kind, summary):
    return hashlib.sha256(f'{at}|{kind}|{summary}'.encode()).hexdigest()[:12]


def set_status(data, summary, web_ok, delivered=True, now=None, kind=None, delivered_at=None, mood=None, points=None):
    now = now or ai.now_utc()
    live = Path(data) / 'okx_live'
    if not live.is_dir():
        raise SystemExit(f'{live} 不存在（--data 应为跟单数据目录，例如 /var/lib/modi-okx-live）')
    if kind is not None and kind not in ai.GROK_KINDS:
        raise SystemExit(f'--kind 只能是 {" / ".join(ai.GROK_KINDS)}')
    if mood is not None and mood not in ai.GROK_MOODS:
        raise SystemExit(f'--mood 只能是 {" / ".join(ai.GROK_MOODS)}')
    at = delivered_at or now
    if at - now > FUTURE_SLACK:
        raise SystemExit('--delivered-at 不能晚于现在 5 分钟以上')
    text = ai.clean_text(summary) or ''
    old = ai.read_json(live / ai.GROK_FILE) or {}
    hist = ai.history_rows(old)
    doc = dict(old)
    doc.update(web_ok=bool(web_ok), checked_at=ai.iso(now))
    if delivered and text:
        stamp, k = ai.iso(at), kind or 'other'
        pts = [x for x in (ai.clean_text(p, ai.POINT_MAX) for p in (points or [])[:ai.POINTS_MAX]) if x]
        row = ai.ls.clean(dict(id=delivery_id(stamp, k, text), kind=k, delivered_at=stamp, summary=text, mood=mood, points=pts or None))
        hist = [r for r in hist if r['id'] != row['id']] + [row]
        hist.sort(key=lambda r: r['delivered_at'], reverse=True)
        hist = hist[:ai.GROK_HISTORY_MAX]
    if delivered and hist:
        top = hist[0]
        doc.update(last_delivery_at=top['delivered_at'], summary=top['summary'], kind=top['kind'], mood=top.get('mood'))
    elif not delivered:
        doc['last_delivery_at'] = ai.ls.stamp(old.get('last_delivery_at'))
    else:                                      # delivered without a usable summary: old behaviour
        doc.update(last_delivery_at=ai.iso(at), summary=text)
    doc['history'] = hist
    ai.write_private(live / ai.GROK_FILE, doc)
    return doc


def pin(data, ref=None, note=None, unpin=None, now=None):
    """Server-side pins shown in the user's 我的置顶 (newest first, at most 10). ref = a delivery id; note = free text."""
    now = now or ai.now_utc()
    live = Path(data) / 'okx_live'
    if not live.is_dir():
        raise SystemExit(f'{live} 不存在')
    doc = ai.read_json(live / ai.GROK_FILE) or {}
    pins = ai.pin_rows(doc)
    if unpin:
        pins = [p for p in pins if p['id'] != unpin and p.get('ref') != unpin]
    else:
        if ref and not any(r['id'] == ref for r in ai.history_rows(doc)):
            raise SystemExit(f'没有 id 为 {ref} 的交付（用 show 查看 history）')
        text = ai.clean_text(note) if note else None
        if not ref and not text:
            raise SystemExit('需要 --ref 或 --note')
        stamp = ai.iso(now)
        row = ai.ls.clean(dict(id=delivery_id(stamp, 'pin', f'{ref}|{text}'), at=stamp, ref=ref, note=text))
        pins = [row] + [p for p in pins if not (ref and p.get('ref') == ref)]
    doc['pins'] = pins[:ai.PINS_MAX]
    ai.write_private(live / ai.GROK_FILE, doc)
    return doc['pins']


def main(argv=None):
    ap = argparse.ArgumentParser(description='Grok 智能体交付记录 / 心跳（写 okx_live/grok_status.json，看板 AI 节点状态与 MODI 伙伴读取）')
    ap.add_argument('--data', required=True, type=Path, help='跟单数据目录（例如 /var/lib/modi-okx-live）')
    sub = ap.add_subparsers(dest='command', required=True)
    s = sub.add_parser('set', help='记录一次交付')
    s.add_argument('--summary', required=True, help='一句话结论（例如：最新新闻情绪：中性），最多 120 字')
    s.add_argument('--web-ok', required=True, type=flag, help='联网检查是否正常：1 / 0')
    s.add_argument('--delivered', type=flag, default=True, help='1 = 本次有交付（默认）；0 = 只记录检查')
    s.add_argument('--kind', choices=tuple(ai.GROK_KINDS), help='交付类型：news 新闻情绪 / web 联网分析 / signal_review 信号复核 / evolution 策略进化 / latency 开仓延迟实测 / other')
    s.add_argument('--delivered-at', type=when, help='交付时间（ISO，带 Z 或 +07:00；默认现在）')
    s.add_argument('--mood', choices=ai.GROK_MOODS, help='情绪：bearish 偏空 / bullish 偏多 / neutral 中性 / warning 警示 / info 信息')
    s.add_argument('--point', action='append', default=[], help='要点（可重复，最多 5 条，每条 ≤ 80 字；用于今日新闻摘要）')
    pp = sub.add_parser('pin', help='替用户置顶：--ref 交付 id 或 --note 文字')
    pp.add_argument('--ref'); pp.add_argument('--note')
    up = sub.add_parser('unpin', help='取消置顶：--id 置顶 id 或交付 id')
    up.add_argument('--id', required=True)
    sub.add_parser('show', help='显示当前心跳与颜色')
    args = ap.parse_args(argv)
    if args.command == 'set':
        out = set_status(args.data, args.summary, args.web_ok, args.delivered, kind=args.kind,
                         delivered_at=args.delivered_at, mood=args.mood, points=args.point)
    elif args.command == 'pin':
        out = pin(args.data, ref=args.ref, note=args.note)
    elif args.command == 'unpin':
        out = pin(args.data, unpin=args.id)
    else:
        live = Path(args.data) / 'okx_live'
        doc = ai.read_json(live / ai.GROK_FILE)
        out = dict(file=doc, view=ai.grok_view(doc, ai.now_utc(), ai.read_json(live / ai.EVOLUTION_FILE)))
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
