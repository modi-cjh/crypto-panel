#!/usr/bin/env python3
"""SIGNAL WATCH: start the live mirror as soon as GitHub publishes a new evolve/signals.json, instead of waiting for :50.

Why: the champions' signals are written by the GitHub Actions workflow paper-trading.yml (cron '17 */4', but GitHub
starts scheduled runs late or drops them, so in practice about twice a day at random times) and pushed to paper-data.
The live mirror okx-live@run only ran from okx-live.timer at :50, so every new signal waited ~0–60 min (median ~32 min).

What this does, and nothing more:
  * every OKX_WATCH_INTERVAL_S seconds (default 30, minimum 15) one `git ls-remote` of refs/heads/paper-data: git's
    smart-HTTP ref listing, a few hundred bytes, not the REST API (whose unauthenticated limit is 60 / hour / IP).
  * when that commit changes: download the file AT THAT COMMIT (raw.githubusercontent.com/<sha>/…, immutable, so the
    5-minute CDN cache of the branch URL cannot hand back the old file), check it with fetch_signals.valid, skip it if
    its updated_at is not newer than the last one triggered (dedupe) or already older than the trader's max age.
  * write <watch>/latest.json (the hint fetch_signals.py uses to get the same commit) and then <watch>/trigger.
    The systemd path unit okx-signal-watch.path starts okx-live@run.service when <watch>/trigger is written: the
    exact unit the :50 timer starts, so the open switch (paused), the DeepSeek AI entry gate, the 25 % daily hard stop,
    staleness checks and every other rule are the same code. systemd never runs okx-live@run twice at once, and the
    trader also holds <data>/.trader.lock.
  * if the trader's own copy (<data>/evolve/signals.json) is still older than the new signal OKX_WATCH_RECHECK_S later
    (e.g. the trigger landed while a :50 run was already past its download), it writes the trigger again, at most
    MAX_RETRIGGER times per signal.
Read-only towards GitHub: GET requests only, no credentials, never pushes. It holds no OKX or DeepSeek keys and does
not talk to OKX. Any error → back off (60 s doubling to 15 min) and do nothing (fail closed: the :50 timer still runs).
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runtime_guard import atomic_json  # noqa: E402

REPO = 'modi-cjh/crypto-panel'
BRANCH, FILE = 'paper-data', 'evolve/signals.json'
GIT_URL = f'https://github.com/{REPO}.git'
RAW_URL = 'https://raw.githubusercontent.com/' + REPO + '/{sha}/' + FILE
WATCH_DIR = Path('/var/lib/modi-okx-watch')
DATA_DIR = Path('/var/lib/modi-okx-live')
INTERVAL_S, MIN_INTERVAL_S = 30, 15
RECHECK_S, MAX_RETRIGGER = 120, 3
BACKOFF_MAX_S = 900
SHA_RE = re.compile(r'[0-9a-f]{40}')
UA = 'modi-okx-signal-watch (read-only)'


def parse_ts(v):
    try:
        t = datetime.fromisoformat(str(v).replace('Z', '+00:00'))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def http_get(url, headers=None, timeout=20):
    """GET only. Returns (status, headers dict lower-case, body text). 304 / 4xx / 5xx come back as a status."""
    req = urllib.request.Request(url, headers={'User-Agent': UA, **(headers or {})}, method='GET')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read(2_000_000).decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, ''


def git_head(url=None, timeout=20):
    """Latest paper-data commit via git's smart-HTTP ref listing (`git ls-remote`): no REST API quota, a few hundred bytes."""
    import subprocess
    out = subprocess.run(['git', 'ls-remote', url or GIT_URL, f'refs/heads/{BRANCH}'], capture_output=True, text=True,
                         timeout=timeout, env={'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'GIT_TERMINAL_PROMPT': '0',
                                               'HOME': os.environ.get('HOME', '/tmp'), 'GIT_CONFIG_NOSYSTEM': '1'})
    if out.returncode != 0:
        raise RuntimeError(f'git ls-remote 退出码 {out.returncode}')
    sha = out.stdout.split()[0] if out.stdout.split() else ''
    if not SHA_RE.fullmatch(sha):
        raise ValueError('git ls-remote 输出格式不符')
    return sha


class Watcher:
    def __init__(self, watch_dir=WATCH_DIR, data_dir=DATA_DIR, head=git_head, get=http_get, clock=time.time, now=None,
                 raw_url=RAW_URL, recheck_s=RECHECK_S, max_age_ms=None, log=print):
        self.dir, self.data = Path(watch_dir), Path(data_dir)
        self.head, self.get, self.clock, self.raw_url, self.log = head, get, clock, raw_url, log
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.recheck_s = recheck_s
        if max_age_ms is None:
            from okx_demo_trader import signal_timing        # the trader's own max age (github mode: 9 h)
            _, max_age_ms, _ = signal_timing()
        self.max_age_ms = max_age_ms
        self.state_path = self.dir / 'watch_state.json'
        try:
            self.st = json.loads(self.state_path.read_text())
            assert isinstance(self.st, dict)
        except (OSError, ValueError, AssertionError):
            self.st = {}
        self.wait_until = 0.0
        self.errors = 0

    def save(self):
        atomic_json(self.state_path, self.st)

    def backoff(self, why, until=None):
        self.errors += 1
        delay = min(BACKOFF_MAX_S, 60 * 2 ** min(self.errors - 1, 4))
        self.wait_until = max(until or 0, self.clock() + delay)
        self.st['last_error'] = dict(at=self.now().isoformat(timespec='seconds'), why=why[:200])
        self.save()
        self.log(f'信号监视：{why}，{int(self.wait_until - self.clock())} 秒后再试')

    def trader_updated_at(self):
        try:
            return parse_ts(json.loads((self.data / 'evolve' / 'signals.json').read_text()).get('updated_at'))
        except (OSError, ValueError, AttributeError):
            return None

    def trigger(self, sig_updated_at, sha, why):
        """The path unit fires on close-after-write of this file: a plain write (not a rename)."""
        self.dir.mkdir(parents=True, exist_ok=True)
        with open(self.dir / 'trigger', 'w') as f:
            f.write(json.dumps(dict(at=self.now().isoformat(timespec='seconds'), sha=sha, updated_at=sig_updated_at, why=why)) + '\n')
        self.st.update(triggered_at=self.clock(), triggers=int(self.st.get('triggers') or 0) + 1)
        self.save()
        self.log(f'信号监视：触发 okx-live@run（{why}）· 信号 {sig_updated_at} · {sha[:8]}')

    def check(self):
        """One poll. Returns 'wait' / 'same' / 'new' / 'dup' / 'stale' / 'bad' / 'error' / 'retrigger'."""
        if self.clock() < self.wait_until:
            return 'wait'
        try:
            sha = self.head()
            assert isinstance(sha, str) and SHA_RE.fullmatch(sha)
        except Exception as e:                                  # noqa: BLE001 — network: back off, never crash-loop
            self.backoff(f'读取 {BRANCH} 最新提交失败（{type(e).__name__}）'); return 'error'
        self.errors = 0
        self.st['checked_at'] = self.now().isoformat(timespec='seconds')
        if sha == self.st.get('sha'):
            return self.maybe_retrigger() or 'same'
        return self.on_commit(sha)

    def on_commit(self, sha):
        from fetch_signals import valid
        try:
            status, _, body = self.get(self.raw_url.format(sha=sha), {})
            sig = json.loads(body) if status == 200 else None
        except Exception as e:                                  # noqa: BLE001
            self.backoff(f'下载 signals.json 失败（{type(e).__name__}）'); return 'error'
        if status != 200:
            self.backoff(f'下载 signals.json 返回 HTTP {status}'); return 'error'
        self.st['sha'] = sha
        if not valid(sig):
            self.save(); self.log(f'信号监视：{sha[:8]} 的 signals.json 格式不符，不触发'); return 'bad'
        ts = parse_ts(sig['updated_at'])
        last = parse_ts(self.st.get('updated_at'))
        if ts is None:
            self.save(); return 'bad'
        if last is not None and ts <= last:
            self.save(); self.log(f'信号监视：{sha[:8]} 没有更新的信号（{sig["updated_at"]}），不重复触发'); return 'dup'
        age_ms = (self.now() - ts).total_seconds() * 1000
        if age_ms > self.max_age_ms or age_ms < -5 * 60_000:
            self.st['updated_at'] = sig['updated_at']
            self.save(); self.log(f'信号监视：{sha[:8]} 的信号已过期或时间异常，不触发'); return 'stale'
        self.st.update(updated_at=sig['updated_at'], seen_at=self.clock(), retriggers=0)
        atomic_json(self.dir / 'latest.json', dict(sha=sha, updated_at=sig['updated_at'], url=self.raw_url.format(sha=sha),
                                                    seen_at=self.now().isoformat(timespec='seconds')))
        self.trigger(sig['updated_at'], sha, '新信号')
        return 'new'

    def maybe_retrigger(self):
        """The trader's copy should catch up within one run; if it does not, write the trigger again (bounded)."""
        want = parse_ts(self.st.get('updated_at'))
        if want is None or not self.st.get('seen_at') or int(self.st.get('retriggers') or 0) >= MAX_RETRIGGER:
            return None
        if (self.now() - want).total_seconds() * 1000 > self.max_age_ms:
            return None
        have = self.trader_updated_at()
        if have is not None and have >= want:
            return None
        if self.clock() - float(self.st.get('triggered_at') or 0) < self.recheck_s:
            return None
        self.st['retriggers'] = int(self.st.get('retriggers') or 0) + 1
        self.trigger(self.st['updated_at'], self.st.get('sha', ''), f"跟单副本仍是旧信号，第 {self.st['retriggers']} 次重触发")
        return 'retrigger'

    def loop(self, interval, stop=lambda: False, sleep=time.sleep):
        while not stop():
            try:
                self.check()
            except Exception as e:                              # noqa: BLE001
                self.backoff(f'内部错误 {type(e).__name__}: {e}')
            sleep(interval)


def interval_from_env(env=None):
    env = os.environ if env is None else env
    try:
        v = int(str(env.get('OKX_WATCH_INTERVAL_S', '')).strip() or INTERVAL_S)
    except ValueError:
        v = INTERVAL_S
    return max(MIN_INTERVAL_S, min(v, 3600))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--watch', type=Path, default=WATCH_DIR)
    ap.add_argument('--data', type=Path, default=DATA_DIR)
    ap.add_argument('--once', action='store_true', help='one poll, print the result, exit')
    args = ap.parse_args(argv)
    if str(os.environ.get('OKX_SIGNAL_MODE', '')).strip().lower() == 'hourly':
        raise SystemExit('OKX_SIGNAL_MODE=hourly：信号由 okx-signals.service 直接触发跟单，不需要本监视器')
    w = Watcher(args.watch, args.data)
    if args.once:
        print(w.check()); return
    iv = interval_from_env()
    print(f'信号监视启动：每 {iv} 秒查一次 GitHub {BRANCH}/{FILE}（条件请求，只读）；新信号 → 写 {args.watch / "trigger"} → okx-live@run')
    w.loop(iv)


if __name__ == '__main__':
    main()
