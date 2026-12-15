#!/usr/bin/env python3
"""Apply the live master switch to the trader state right away (no trading cycle, no OKX request, no key).

Started by okx-master-apply.path whenever /var/lib/modi-okx-control/master_switch.json changes (the read API replaces it
atomically on POST /control/master). Takes the trader lock /var/lib/modi-okx-live/.trader.lock (waits while a trader run is
in progress, so that run cannot overwrite the result with its older in-memory state), then applies the switch exactly like
the start of a trader run (tools/master_switch.apply): OFF -> paused=True every time; ON -> paused=False once per new
revision; invalid file -> paused=True (fail closed); missing file -> legacy no-op. Writes state.json only when something
changed, and mirrors paused / master_switch into summary.json so the dashboard's module dots match. Idempotent: touching
the file with the same content and revision changes nothing.
"""
import argparse
import contextlib
import fcntl
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import master_switch  # noqa: E402
from runtime_guard import atomic_json  # noqa: E402

LOCK_WAIT_S = 280


@contextlib.contextmanager
def trader_lock(data, wait_s=LOCK_WAIT_S):
    """Same lock file and semantics as okx_demo_trader.trader_lock (exclusive flock, wait, then give up)."""
    data = Path(data)
    f = open(data / '.trader.lock', 'a+')
    try:
        deadline = time.monotonic() + wait_s
        while True:
            try:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise SystemExit(f'跟单进程仍在运行（等了 {wait_s} 秒），总开关本次未即时应用；下一轮跟单开始时会应用。')
                time.sleep(0.1)
        yield
    finally:
        f.close()


def iso(now=None):
    return (now or datetime.now(timezone.utc)).isoformat(timespec='seconds').replace('+00:00', 'Z')


def apply_now(data, switch_file=None, wait_s=LOCK_WAIT_S):
    data = Path(data)
    out = data / 'okx_live'
    state_path = out / 'state.json'
    path = Path(switch_file) if switch_file else master_switch.switch_path()
    with trader_lock(data, wait_s):
        control, error = master_switch.read(path)
        if not state_path.exists():
            print('没有实盘状态文件，未应用总开关。')
            return None
        state = json.loads(state_path.read_text())
        if state.get('mode', 'demo') != 'live':
            raise SystemExit(f'{state_path} 不是实盘状态，未应用总开关。')
        before = json.dumps(state, sort_keys=True)
        status = master_switch.apply(state, control, error)
        changed = json.dumps(state, sort_keys=True) != before
        if changed:
            atomic_json(state_path, state)
        summary_path = out / 'summary.json'
        summary_changed = False
        if summary_path.exists() and status.get('configured'):
            try:
                summary = json.loads(summary_path.read_text())
            except (OSError, ValueError):
                summary = None
            if isinstance(summary, dict):
                old = summary.get('master_switch') if isinstance(summary.get('master_switch'), dict) else {}
                new = {k: v for k, v in status.items() if k != 'transition'}
                if 'transition' in old:
                    new['transition'] = old['transition']
                if not changed and status.get('master') == 'on' and isinstance(old.get('modules'), dict):
                    # same revision: keep what the last trader run recorded about the AI modules
                    new['modules'] = {k: old['modules'][k] if isinstance(old['modules'].get(k), bool) else v
                                      for k, v in status['modules'].items()}
                if summary.get('paused') != bool(state.get('paused')) or old != new:
                    summary['paused'] = bool(state.get('paused'))
                    summary['master_switch'] = new
                    atomic_json(summary_path, summary)
                    summary_changed = True
    result = dict(at=iso(), master=status.get('master'), rev=status.get('rev'), applied=status.get('applied'),
                  applied_rev=status.get('applied_rev'), paused=bool(state.get('paused')),
                  state_changed=changed, summary_changed=summary_changed, error=error)
    print('总开关即时应用：' + json.dumps(result, ensure_ascii=False))
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('command', choices=['apply'])
    ap.add_argument('--data', type=Path, default=Path('/var/lib/modi-okx-live'))
    ap.add_argument('--switch-file', default=None)
    ap.add_argument('--lock-wait', type=float, default=LOCK_WAIT_S)
    args = ap.parse_args(argv)
    apply_now(args.data, args.switch_file, args.lock_wait)


if __name__ == '__main__':
    main()
