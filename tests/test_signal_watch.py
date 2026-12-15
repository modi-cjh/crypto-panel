"""SIGNAL WATCH (tools/signal_watch.py) + its hooks in fetch_signals.py and okx_demo_trader.py. No real network:
GitHub is a local HTTP server, OKX is the fake curl from test_okx_live_mode, DeepSeek is a stub caller.

The end-to-end class is the sandbox run: publish a fresh signal → the watcher sees the new commit → writes the trigger →
(stand-in for okx-signal-watch.path) fetch_signals + okx_demo_trader exactly as okx-live@run runs them → the order POST.
Set SIGNAL_WATCH_TIMING=<file> to get the measured times as JSON.
"""
import http.server
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ai_supervisor as ai  # noqa: E402
import fetch_signals  # noqa: E402
import okx_demo_trader as odt  # noqa: E402
import signal_watch as sw  # noqa: E402
import test_okx_live_mode as tlm  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent)); from ug111_legacy import setUpModule, tearDownModule  # noqa: E402,F401 UG-111: trend filter off for these older suites

SHA1, SHA2, SHA3, SHA4 = ('1' * 40), ('2' * 40), ('3' * 40), ('4' * 40)
NOW = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)


def sig_at(ts, inst='BTC-USDT-SWAP'):
    return dict(updated_at=ts.isoformat().replace('+00:00', 'Z'), instruments=[inst],
                positions={inst: dict(side=1, entry=70000.0, stop=68600.0, opened=int(ts.timestamp() * 1000))})


class FakeGitHub:
    """head() and get() for the Watcher without a server."""
    def __init__(self):
        self.sha, self.files, self.gets, self.fail = SHA1, {}, [], None

    def head(self):
        if self.fail:
            raise self.fail
        return self.sha

    def get(self, url, headers=None):
        self.gets.append(url)
        for sha, body in self.files.items():
            if sha in url:
                return 200, {}, json.dumps(body)
        return 404, {}, ''


class WatcherTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.watch, self.data = Path(self.tmp.name) / 'watch', Path(self.tmp.name) / 'data'
        self.gh, self.t = FakeGitHub(), [1000.0]
        self.now = NOW

    def w(self, **kw):
        return sw.Watcher(self.watch, self.data, head=self.gh.head, get=self.gh.get, clock=lambda: self.t[0],
                          now=lambda: self.now, max_age_ms=9 * 3600_000, log=lambda *a: None, **kw)

    def triggers(self):
        f = self.watch / 'trigger'
        return [json.loads(l) for l in f.read_text().splitlines()] if f.exists() else []

    def test_new_signal_triggers_once_and_writes_the_hint(self):
        self.gh.files[SHA1] = sig_at(NOW - timedelta(minutes=2))
        w = self.w()
        self.assertEqual(w.check(), 'new')
        self.assertEqual(self.triggers()[0]['sha'], SHA1)
        hint = json.loads((self.watch / 'latest.json').read_text())
        self.assertEqual((hint['sha'], hint['updated_at']), (SHA1, '2026-12-14T23:58:00Z'))
        self.assertIn(SHA1, hint['url'])                       # the commit's own file, not the CDN-cached branch URL
        self.assertEqual(w.check(), 'same'); self.assertEqual(w.check(), 'same')
        self.assertEqual(len(self.gh.gets), 1)                 # the file is downloaded once per commit

    def test_same_signal_under_a_new_commit_is_not_triggered_again(self):
        self.gh.files[SHA1] = sig_at(NOW - timedelta(minutes=2))
        w = self.w(); w.check()
        (self.watch / 'trigger').unlink()
        self.gh.sha, self.gh.files[SHA2] = SHA2, sig_at(NOW - timedelta(minutes=2))    # e.g. a commit that did not change signals
        self.assertEqual(w.check(), 'dup')
        self.gh.sha, self.gh.files[SHA3] = SHA3, sig_at(NOW - timedelta(minutes=30))   # older than the last one
        self.assertEqual(w.check(), 'dup')
        self.assertEqual(self.triggers(), [])

    def test_dedupe_survives_a_restart(self):
        self.gh.files[SHA1] = sig_at(NOW - timedelta(minutes=2))
        self.w().check(); (self.watch / 'trigger').unlink()
        self.assertEqual(self.w().check(), 'same')
        self.assertEqual(self.triggers(), [])

    def test_stale_bad_or_future_signals_never_trigger(self):
        w = self.w()
        self.gh.files[SHA1] = sig_at(NOW - timedelta(hours=10))
        self.assertEqual(w.check(), 'stale')
        self.gh.sha, self.gh.files[SHA2] = SHA2, {'updated_at': 'x', 'positions': 'nope'}
        self.assertEqual(w.check(), 'bad')
        self.gh.sha, self.gh.files[SHA3] = SHA3, sig_at(NOW + timedelta(hours=1))
        self.assertEqual(w.check(), 'stale')
        self.assertEqual(self.triggers(), [])

    def test_errors_back_off_and_do_nothing(self):
        self.gh.fail = RuntimeError('net down')
        w = self.w()
        self.assertEqual(w.check(), 'error'); self.assertEqual(w.check(), 'wait')
        self.assertEqual(w.wait_until - self.t[0], 60)
        self.t[0] += 61; self.assertEqual(w.check(), 'error')
        self.assertEqual(w.wait_until - self.t[0], 120)      # doubling, capped at 15 min
        self.gh.fail = None; self.t[0] += 121
        self.gh.files[SHA1] = sig_at(NOW)
        self.assertEqual(w.check(), 'new'); self.assertEqual(w.errors, 0)
        self.gh.sha = SHA2                                  # commit whose file is missing (404): back off, no trigger
        self.assertEqual(w.check(), 'error'); self.assertEqual(w.st['triggers'], 1)

    def test_head_must_be_a_full_sha(self):
        self.gh.sha = 'refs/heads/paper-data'
        self.assertEqual(self.w().check(), 'error')

    def test_retrigger_when_the_trader_copy_stays_old_bounded(self):
        self.gh.files[SHA1] = sig_at(NOW - timedelta(minutes=2))
        w = self.w(recheck_s=120); w.check()
        (self.data / 'evolve').mkdir(parents=True)
        (self.data / 'evolve' / 'signals.json').write_text(json.dumps(sig_at(NOW - timedelta(hours=5))))
        self.assertEqual(w.check(), 'same')                 # too soon
        for i in range(sw.MAX_RETRIGGER):
            self.t[0] += 121; self.assertEqual(w.check(), 'retrigger')
        self.t[0] += 121; self.assertEqual(w.check(), 'same')   # bounded
        self.assertEqual(w.st['triggers'], 1 + sw.MAX_RETRIGGER)

    def test_no_retrigger_once_the_trader_has_the_signal(self):
        self.gh.files[SHA1] = sig_at(NOW - timedelta(minutes=2))
        w = self.w(); w.check()
        (self.data / 'evolve').mkdir(parents=True)
        (self.data / 'evolve' / 'signals.json').write_text(json.dumps(sig_at(NOW - timedelta(minutes=2))))
        self.t[0] += 1000
        self.assertEqual(w.check(), 'same'); self.assertEqual(w.st['triggers'], 1)

    def test_only_get_requests_and_never_a_push(self):
        src = (Path(sw.__file__)).read_text()
        self.assertIn("method='GET'", src)
        for bad in ('git push', "'push'", 'POST', 'PUT', 'PATCH', 'DELETE', 'OKX_API_KEY', 'DEEPSEEK_API_KEY'):
            self.assertNotIn(bad, src, bad)

    def test_interval_bounds(self):
        self.assertEqual(sw.interval_from_env({}), 30)
        self.assertEqual(sw.interval_from_env({'OKX_WATCH_INTERVAL_S': '5'}), 15)
        self.assertEqual(sw.interval_from_env({'OKX_WATCH_INTERVAL_S': 'x'}), 30)
        self.assertEqual(sw.interval_from_env({'OKX_WATCH_INTERVAL_S': '99999'}), 3600)

    def test_hourly_mode_refuses_to_start(self):
        with mock.patch.dict(os.environ, {'OKX_SIGNAL_MODE': 'hourly'}), self.assertRaises(SystemExit):
            sw.main(['--watch', str(self.watch), '--data', str(self.data), '--once'])

    def test_units(self):
        root = Path(__file__).resolve().parents[1] / 'deploy' / 'live'
        unit = (root / 'okx-signal-watch.service').read_text()
        self.assertIn('User=modi-live', unit); self.assertIn('InaccessiblePaths=-/etc/modi-okx-live', unit)
        self.assertNotIn('EnvironmentFile', unit)
        self.assertIn('ReadOnlyPaths=/var/lib/modi-okx-live', unit)
        path = (root / 'okx-signal-watch.path').read_text()
        self.assertIn('PathChanged=/var/lib/modi-okx-watch/trigger', path)
        self.assertIn('Unit=okx-live@run.service', path)     # the same unit as the :50 timer: every rule reused
        self.assertIn('Unit=okx-live@run.service', (root / 'okx-live.timer').read_text())


class FetchHintTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.hint = self.tmp / 'latest.json'
        self.old, self.new = sig_at(NOW - timedelta(hours=4)), sig_at(NOW - timedelta(minutes=1))

    def fake_fetch(self, url, curl='curl'):
        self.urls.append(url)
        if SHA1 in url:
            return self.new
        return self.old

    def go(self, hint):
        self.urls = []
        if hint is not None:
            self.hint.write_text(json.dumps(hint))
        with mock.patch.object(fetch_signals, 'fetch', self.fake_fetch), redirect_stdout(io.StringIO()):
            return fetch_signals.fetch_with_hint(hint=self.hint)

    def test_newer_hint_gets_the_commit_file(self):
        self.assertEqual(self.go(dict(sha=SHA1, updated_at=self.new['updated_at'])), self.new)
        self.assertEqual(self.urls[1], f'{fetch_signals.RAW_PREFIX}{SHA1}/evolve/signals.json')

    def test_no_or_bad_or_older_hint_keeps_the_branch_file(self):
        self.assertEqual(self.go(None), self.old)
        self.assertEqual(self.go(dict(sha='../../x', updated_at=self.new['updated_at'])), self.old)
        self.assertEqual(self.go(dict(sha=SHA2, updated_at=self.old['updated_at'])), self.old)
        self.assertEqual(len(self.urls), 1)
        self.hint.write_text('{not json'); self.urls = []
        with mock.patch.object(fetch_signals, 'fetch', self.fake_fetch):
            self.assertEqual(fetch_signals.fetch_with_hint(hint=self.hint), self.old)

    def test_hint_can_never_make_the_copy_older(self):
        self.new, self.old = self.old, self.new          # the commit file is OLDER than the branch file
        self.assertEqual(self.go(dict(sha=SHA1, updated_at=(NOW + timedelta(minutes=5)).isoformat())), self.old)


class TraderLockTests(unittest.TestCase):
    def test_second_process_waits_then_refuses(self):
        d = Path(tempfile.mkdtemp())
        with odt.trader_lock(d):
            t0 = time.monotonic()
            with self.assertRaises(SystemExit) as e:
                with odt.trader_lock(d, wait_s=1):
                    self.fail('ran while locked')
            self.assertGreaterEqual(time.monotonic() - t0, 1)
            self.assertIn('另一个跟单进程', str(e.exception.code))
        with odt.trader_lock(d, wait_s=0):                 # released
            pass

    def test_waiting_run_goes_ahead_when_the_first_finishes(self):
        d = Path(tempfile.mkdtemp()); order = []
        def first():
            with odt.trader_lock(d):
                order.append('a-start'); time.sleep(0.6); order.append('a-end')
        th = threading.Thread(target=first); th.start(); time.sleep(0.1)
        with odt.trader_lock(d, wait_s=5):
            order.append('b')
        th.join()
        self.assertEqual(order, ['a-start', 'a-end', 'b'])  # never overlapping


TIMED_CURL = tlm.FAKE_CURL.replace('f.write(json.dumps(dict(argv=argv,', 'f.write(json.dumps(dict(t=__import__("time").time(), argv=argv,')


class _GitHubHandler(http.server.BaseHTTPRequestHandler):
    site = {}

    def do_GET(self):  # noqa: N802
        body = self.site.get(self.path)
        if body is None:
            self.send_response(404); self.end_headers(); return
        data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(200); self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)

    def log_message(self, *a):
        pass


class SandboxEndToEnd(unittest.TestCase):
    """Fresh signal → order POST in seconds, through the real watcher, fetch_signals and okx_demo_trader (live mode,
    OKX_DRY_RUN=0 against the fake curl), with the DeepSeek gate on (stub caller) and the 25 % stop in force."""
    INTERVAL = 1.0           # the sandbox polls every second; production polls every 30 s (OKX_WATCH_INTERVAL_S)
    GLOBALS = tlm.LiveModeBase.GLOBALS + ('LIVE_SIGNAL_MAX_AGE', 'OPEN_WINDOW', 'EVOLVED_MAX_LEVERAGE')

    def setUp(self):
        saved = {k: getattr(odt, k) for k in self.GLOBALS if hasattr(odt, k)}
        self.addCleanup(lambda: [setattr(odt, k, v) for k, v in saved.items()])
        self.tmp = Path(tempfile.mkdtemp())
        self.bin, self.data, self.watch = self.tmp / 'bin', self.tmp / 'data', self.tmp / 'watch'
        self.bin.mkdir(); (self.bin / 'curl').write_text(TIMED_CURL); (self.bin / 'curl').chmod(0o755)
        _GitHubHandler.site = {}
        self.srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _GitHubHandler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.shutdown)
        self.base = f'http://127.0.0.1:{self.srv.server_address[1]}'
        self.gate_calls, self.runs, self.stop = [], [], threading.Event()
        self.addCleanup(self.stop.set)
        self.real_path = os.environ.get('PATH', '/usr/bin:/bin')

    # --- the "GitHub" side
    def publish(self, sha, sig, branch_sig=None):
        """New commit: the commit file is live at once, the branch URL still serves the old file (CDN cache)."""
        _GitHubHandler.site[f'/raw/{sha}/evolve/signals.json'] = sig
        _GitHubHandler.site['/raw/paper-data/evolve/signals.json'] = branch_sig or sig
        _GitHubHandler.site['/head'] = sha
        return time.time()

    # --- the okx-live@run stand-in, started by the path-unit stand-in
    def unit_run(self):
        t0 = time.time()
        with mock.patch.object(fetch_signals, 'URL', f'{self.base}/raw/paper-data/evolve/signals.json'), \
                mock.patch.object(fetch_signals, 'RAW_PREFIX', f'{self.base}/raw/'), \
                mock.patch.dict(os.environ, {'PATH': self.real_path, 'OKX_WATCH_HINT': str(self.watch / 'latest.json')}), \
                redirect_stdout(io.StringIO()):
            fetch_signals.main(['--data', str(self.data)])
        gate = ai.EntryGate('k', settings=ai.gate_settings({}), caller=self.deepseek, folder=str(self.tmp / 'gate'),
                            market=lambda insts, deadline_s=0: {}, news=lambda folder, now: {'items': []},
                            stats=lambda folder, now: {'nodes': {}})
        env = {'PATH': f'{self.bin}{os.pathsep}{self.real_path}', 'OKX_API_KEY': tlm.KEY, 'OKX_API_SECRET': tlm.SECRET,
               'OKX_API_PASSPHRASE': tlm.PASS, 'OKX_TRADING_MODE': 'live', 'OKX_DRY_RUN': '0', 'OKX_AI_GATE': '1'}
        out = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(ai.EntryGate, 'from_env', lambda folder, **kw: gate), \
                mock.patch.object(sys, 'argv', ['okx_demo_trader.py', '--data', str(self.data), '--action', 'run']), \
                redirect_stdout(out), redirect_stderr(out):
            try:
                odt.main()
            except SystemExit as e:
                out.write(f'exit {e.code}')
        self.runs.append(dict(start=t0, end=time.time(), out=out.getvalue()))

    def deepseek(self, messages, k):
        self.gate_calls.append(time.time())
        return json.dumps({'decision': 'approve', 'confidence': 80, 'reason_zh': 'BTC 1 小时 +1.20%，顺势',
                           'sizing': dict(order_count=1, leverage=5, contribution_ratio=.01),
                           'signal_quality': {'verdict': 'good', 'regime_match': 'match', 'note_zh': '样本外盈亏比 1.4'},
                           'anomaly': {'level': 'none', 'note_zh': ''},
                           'news': {'impact': 'neutral', 'risk': 'low', 'headlines_used': [], 'note_zh': ''}}), {'prompt_tokens': 1}

    def start(self):
        w = sw.Watcher(self.watch, self.data, head=lambda: sw.http_get(f'{self.base}/head')[2], get=sw.http_get,
                       raw_url=self.base + '/raw/{sha}/evolve/signals.json', log=lambda *a: None)
        threading.Thread(target=w.loop, args=(self.INTERVAL, self.stop.is_set), daemon=True).start()

        def path_unit():                                  # stand-in for okx-signal-watch.path (inotify there)
            seen = None
            while not self.stop.is_set():
                f = self.watch / 'trigger'
                m = f.stat().st_mtime_ns if f.exists() else None
                if m is not None and m != seen:
                    seen = m; self.unit_run()
                time.sleep(0.05)
        threading.Thread(target=path_unit, daemon=True).start()
        return w

    def requests(self):
        log = self.bin / 'requests.jsonl'
        rows = [json.loads(l) for l in log.read_text().splitlines()] if log.exists() else []
        log.unlink(missing_ok=True)
        return rows

    def wait_runs(self, n, timeout=None):
        end = time.time() + (timeout or max(30, 3 * self.INTERVAL))
        while len(self.runs) < n and time.time() < end:
            time.sleep(0.05)
        self.assertGreaterEqual(len(self.runs), n, 'the trader was not started')

    def state(self, **kw):
        p = self.data / 'okx_live' / 'state.json'
        s = json.loads(p.read_text()); s.update(kw); p.write_text(json.dumps(s))

    def fresh(self, minutes=1):
        now = datetime.now(timezone.utc)
        return tlm.signals(age_hours=minutes / 60) | {'updated_at': (now - timedelta(minutes=minutes)).isoformat()}

    def test_fresh_signal_to_order_in_seconds_with_gate_and_dedupe(self):
        stale = tlm.signals(age_hours=10)
        _GitHubHandler.site.update({'/head': SHA1, f'/raw/{SHA1}/evolve/signals.json': stale,
                                    '/raw/paper-data/evolve/signals.json': stale})
        self.start(); time.sleep(1.5)
        self.assertEqual(self.runs, [])                       # an old signal at start-up: nothing triggered

        # 1. open switch paused (a new live mirror starts paused): the run happens, no order, no gate call
        t_pub = self.publish(SHA2, self.fresh(3), branch_sig=stale)
        self.wait_runs(1)
        reqs = self.requests()
        self.assertEqual([r for r in reqs if r['method'] == 'POST'], [], self.runs[-1]['out'])
        self.assertEqual(self.gate_calls, [])
        paused_delay = self.runs[-1]['start'] - t_pub
        self.assertTrue(json.loads((self.data / 'okx_live' / 'state.json').read_text())['paused'])

        # 2. sandbox-only paused=False; a NEW signal (the branch URL still serves the stale file)
        self.state(paused=False)
        t_pub = self.publish(SHA3, self.fresh(1), branch_sig=stale)
        self.wait_runs(2)
        reqs = self.requests()
        orders = [r for r in reqs if r['method'] == 'POST' and r['path'] == '/api/v5/trade/order']
        self.assertEqual(len(orders), 1, self.runs[-1]['out'])
        self.assertEqual(len(self.gate_calls), 1)
        self.assertLess(self.gate_calls[0], orders[0]['t'])   # DeepSeek is asked before the order goes out
        delay = orders[0]['t'] - t_pub
        self.assertLess(delay, self.INTERVAL + 10)

        # 3. same signal again under another commit: not triggered again; nothing re-opened
        self.publish(SHA4, json.loads(json.dumps(_GitHubHandler.site[f'/raw/{SHA3}/evolve/signals.json'])))
        time.sleep(2.5 * self.INTERVAL)
        self.assertEqual(len(self.runs), 2)

        timing = dict(paused_publish_to_run_start_s=round(paused_delay, 3),
                      publish_to_order_s=round(delay, 3), publish_to_gate_s=round(self.gate_calls[0] - t_pub, 3),
                      gate_to_order_s=round(orders[0]['t'] - self.gate_calls[0], 3),
                      run_start_to_order_s=round(orders[0]['t'] - self.runs[1]['start'], 3), poll_interval_s=self.INTERVAL)
        if os.environ.get('SIGNAL_WATCH_TIMING'):
            Path(os.environ['SIGNAL_WATCH_TIMING']).write_text(json.dumps(timing, indent=1))

    def test_daily_hard_stop_still_blocks_a_watcher_triggered_run(self):
        stale = tlm.signals(age_hours=10)
        _GitHubHandler.site.update({'/head': SHA1, f'/raw/{SHA1}/evolve/signals.json': stale,
                                    '/raw/paper-data/evolve/signals.json': stale})
        self.start(); time.sleep(1.2)
        self.publish(SHA2, self.fresh(3), branch_sig=stale); self.wait_runs(1); self.requests()
        # today's opening equity such that the fake account's 10 000 USDT is a 30 % loss (> 25 %)
        self.state(paused=False, day=odt.local_day(datetime.now(timezone.utc)), day_start=10000 / .70)
        self.publish(SHA3, self.fresh(1), branch_sig=stale); self.wait_runs(2)
        reqs = self.requests()
        self.assertEqual([r for r in reqs if r['path'] == '/api/v5/trade/order'], [], self.runs[-1]['out'])
        self.assertEqual(self.gate_calls, [])
        self.assertTrue(json.loads((self.data / 'okx_live' / 'state.json').read_text())['halted'])


if __name__ == '__main__':
    unittest.main()
