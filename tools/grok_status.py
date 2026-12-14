#!/usr/bin/env python3
"""Grok agent heartbeat for the AI 节点状态 panel (standard library only).

Grok has no API the server could call, so the agent reports itself after each delivery:

  python3 tools/grok_status.py --data /var/lib/modi-okx-live set --summary "最新新闻情绪：中性" --web-ok 1
  python3 tools/grok_status.py --data /var/lib/modi-okx-live show

`set` writes <data>/okx_live/grok_status.json = {last_delivery_at, summary, web_ok, checked_at} atomically (tmp +
os.replace), mode 0600; run as root, the file is chowned to the owner of okx_live/ (modi-live) so the services can read it.
`--delivered 0` only records a check (checked_at / web_ok) and keeps the previous last_delivery_at.
The summary is cleaned (control characters removed, one line, at most 120 characters, nothing key-shaped).
The panel is green when last_delivery_at is within 24 h and web_ok is true (tools/ai_status.py grok_view).
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ai_status as ai  # noqa: E402

FLAG = {'1': True, 'true': True, 'yes': True, '0': False, 'false': False, 'no': False}


def flag(value):
    v = str(value).strip().lower()
    if v not in FLAG:
        raise argparse.ArgumentTypeError('只能是 1 / 0')
    return FLAG[v]


def set_status(data, summary, web_ok, delivered=True, now=None):
    now = now or ai.now_utc()
    live = Path(data) / 'okx_live'
    if not live.is_dir():
        raise SystemExit(f'{live} 不存在（--data 应为跟单数据目录，例如 /var/lib/modi-okx-live）')
    old = ai.read_json(live / ai.GROK_FILE) or {}
    doc = dict(last_delivery_at=ai.iso(now) if delivered else ai.ls.stamp(old.get('last_delivery_at')),
               summary=ai.clean_text(summary) or '', web_ok=bool(web_ok), checked_at=ai.iso(now))
    ai.write_private(live / ai.GROK_FILE, doc)
    return doc


def main(argv=None):
    ap = argparse.ArgumentParser(description='Grok 节点心跳（写 okx_live/grok_status.json，看板 AI 节点状态读取）')
    ap.add_argument('--data', required=True, type=Path, help='跟单数据目录（例如 /var/lib/modi-okx-live）')
    sub = ap.add_subparsers(dest='command', required=True)
    s = sub.add_parser('set', help='记录一次交付')
    s.add_argument('--summary', required=True, help='一句话结论（例如：最新新闻情绪：中性），最多 120 字')
    s.add_argument('--web-ok', required=True, type=flag, help='联网检查是否正常：1 / 0')
    s.add_argument('--delivered', type=flag, default=True, help='1 = 本次有交付（默认）；0 = 只记录检查')
    sub.add_parser('show', help='显示当前心跳与颜色')
    args = ap.parse_args(argv)
    if args.command == 'set':
        out = set_status(args.data, args.summary, args.web_ok, args.delivered)
    else:
        doc = ai.read_json(Path(args.data) / 'okx_live' / ai.GROK_FILE)
        out = dict(file=doc, view=ai.grok_view(doc, ai.now_utc()))
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
