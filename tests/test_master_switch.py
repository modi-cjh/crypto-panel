"""Live master switch fail-safe behavior and its narrowly scoped HTTP control route."""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from http.server import ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import live_readapi as ra  # noqa: E402
import master_switch as ms  # noqa: E402
import ai_supervisor as ai  # noqa: E402


class SwitchStateTests(unittest.TestCase):
    def test_off_forces_pause_every_run_without_clearing_halt(self):
        state = {'paused': False, 'halted': True}
        control = {'master': 'off', 'rev': 4, 'changed_at': '2026-12-15T00:00:00Z', 'source': 'dashboard'}
        status = ms.apply(state, control)
        self.assertTrue(state['paused'])
        self.assertTrue(state['halted'])
        self.assertEqual(status['modules']['entries'], False)
        state['paused'] = False
        ms.apply(state, control)
        self.assertTrue(state['paused'])

    def test_on_unpauses_once_for_new_revision_forces_gate_and_preserves_halt(self):
        state = {'paused': True, 'halted': True}
        control = {'master': 'on', 'rev': 8, 'changed_at': '2026-12-15T00:00:00Z', 'source': 'dashboard'}
        status = ms.apply(state, control)
        self.assertFalse(state['paused'])
        self.assertTrue(state['halted'])
        self.assertEqual(status['modules']['ai_gate'], True)
        state['paused'] = True                 # a later automatic/manual safety pause
        ms.apply(state, control)
        self.assertTrue(state['paused'])       # same revision does not undo it
        ms.apply(state, dict(control, rev=9))
        self.assertFalse(state['paused'])
        self.assertTrue(state['halted'])

    def test_missing_is_legacy_noop_and_invalid_content_fails_closed(self):
        state = {'paused': False, 'halted': False}
        status = ms.apply(state, None, 'missing')
        self.assertFalse(state['paused'])
        self.assertFalse(status['configured'])
        bad = ms.apply(state, None, 'invalid content')
        self.assertTrue(state['paused'])
        self.assertEqual(bad['master'], 'off')
        self.assertTrue(bad['fail_closed'])

    def test_reader_rejects_malformed_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'switch.json'
            path.write_text('{"master":"on","rev":true,"changed_at":"x","source":"x"}')
            value, error = ms.read(path)
        self.assertIsNone(value)
        self.assertEqual(error, 'invalid content')

    def test_standalone_ai_supervisor_skips_check_and_review_when_master_is_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'master_switch.json'
            path.write_text(json.dumps({'master': 'off', 'rev': 1, 'changed_at': '2026-12-15T00:00:00Z', 'source': 'test'}))
            with mock.patch.dict(os.environ, {'OKX_MASTER_SWITCH_FILE': str(path)}), \
                 mock.patch.object(ai, 'run_check') as check, mock.patch.object(ai, 'run_review') as review:
                ai.main(['--data', tmp, '--mode', 'shadow'])
            check.assert_not_called(); review.assert_not_called()


class ControlHTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.switch_file = self.root / 'master_switch.json'
        self.token_file = self.root / 'token'
        self.token_file.write_text('correct-horse-battery')
        self.control = ra.MasterControl(self.switch_file, self.token_file)
        feed = ra.Feed(self.root, object(), control_file=self.switch_file)
        feed.live = b'{"snapshot":{}}'
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), ra.make_handler(feed, ra.RateLimit(), control=self.control))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(timeout=2); self.tmp.cleanup()

    def request(self, body=None, token='correct-horse-battery', method='POST', origin=ra.ALLOWED_ORIGIN, xff=None):
        data = None if body is None else json.dumps(body).encode()
        headers = {'Origin': origin, 'Content-Type': 'application/json'}
        if token is not None:
            headers['Authorization'] = 'Bearer ' + token
        if xff is not None:
            headers['X-Forwarded-For'] = xff
        req = urllib.request.Request(self.url + '/control/master', data=data, headers=headers, method=method)
        try:
            return urllib.request.urlopen(req, timeout=3)
        except urllib.error.HTTPError as exc:
            return exc

    def test_no_token_needed_writes_only_switch_atomically_and_logs_change_with_ip(self):
        response = self.request({'master': 'off'}, token=None)
        self.assertEqual(response.status, 200)
        written = json.loads(self.switch_file.read_text())
        self.assertEqual((written['master'], written['rev'], written['source']), ('off', 1, 'dashboard'))
        self.assertEqual(written['source_ip'], '127.0.0.1')
        self.assertTrue(written['changed_at'].endswith('Z'))
        self.assertEqual(ms.read(self.switch_file)[0]['master'], 'off')          # trader still reads it
        rows = [json.loads(line) for line in (self.root / 'master_switch.jsonl').read_text().splitlines()]
        self.assertEqual((rows[0]['event'], rows[0]['old'], rows[0]['new']), ('change', None, 'off'))
        self.assertEqual(rows[0]['source_ip'], '127.0.0.1')
        self.assertFalse(list(self.root.glob('.master_switch.json*')))
        # older cached page: Authorization header + confirm flag still accepted
        self.assertEqual(self.request({'master': 'off', 'confirm': True}, token='anything').status, 200)
        self.assertEqual(json.loads(self.switch_file.read_text())['rev'], 2)

    def test_missing_token_file_does_not_disable_control(self):
        self.control.token_file = self.root / 'absent-token'
        with mock.patch.dict(os.environ, {'CREDENTIALS_DIRECTORY': str(self.root / 'absent-credentials')}):
            self.assertEqual(self.request({'master': 'off'}, token=None).status, 200)

    def test_request_rate_limit_returns_429_per_ip(self):
        replies = [self.request({'master': 'off'}, token=None).code for _ in range(6)]
        self.assertEqual(replies, [200] * 5 + [429])
        self.assertEqual(self.request({'master': 'off'}, token=None, xff='198.51.100.9').status, 200)
        rows = [json.loads(line) for line in (self.root / 'master_switch.jsonl').read_text().splitlines()]
        self.assertEqual(rows[-2]['event'], 'limited')
        self.assertEqual(json.loads(self.switch_file.read_text())['source_ip'], '198.51.100.9')

    def test_cors_preflight_is_scoped_to_the_control_route_and_allowed_origin(self):
        self.assertEqual(self.request(method='OPTIONS').code, 204)
        self.assertEqual(self.request(method='OPTIONS', origin='https://evil.example').code, 403)

    def test_invalid_body_and_extra_writable_fields_return_400(self):
        import itertools
        ips = (f'203.0.113.{i}' for i in itertools.count(1))   # fresh IP per request: stay under the per-IP limit
        self.assertEqual(self.request({'master': 'on', 'confirm': False}, xff=next(ips)).code, 400)
        self.assertEqual(self.request({'master': 'on', 'confirm': True, 'paused': False}, xff=next(ips)).code, 400)
        self.assertEqual(self.request({'master': 'pause', 'confirm': True}, xff=next(ips)).code, 400)
        self.assertEqual(self.request({'master': 'pause'}, xff=next(ips)).code, 400)
        self.assertEqual(self.request({'master': True}, xff=next(ips)).code, 400)
        self.assertEqual(self.request({'master': 'on', 'paused': False}, xff=next(ips)).code, 400)
        self.assertEqual(self.request(['on'], xff=next(ips)).code, 400)
        self.assertEqual(self.request({'confirm': True}, xff=next(ips)).code, 400)
        self.assertEqual(self.request(method='POST', origin='https://evil.example', body={'master': 'on'}, xff=next(ips)).code, 403)
        self.assertFalse(self.switch_file.exists())

    def test_live_json_embeds_current_switch_and_latest_applied_modules(self):
        data = self.root / 'data'; data.mkdir()
        (data / 'summary.json').write_text(json.dumps({'updated_at': '2026-12-15T01:00:00Z', 'master_switch': {
            'applied': 'on', 'applied_rev': 3, 'modules': {'ai_gate': True, 'entries': True}}}))
        (data / 'state.json').write_text(json.dumps({}))
        feed = ra.Feed(data, object(), control_file=self.switch_file)
        self.switch_file.write_text(json.dumps({'master': 'on', 'rev': 3, 'changed_at': '2026-12-15T00:00:00Z', 'source': 'dashboard'}))
        snapshot = {'updated_at': '2026-12-15T01:00:00Z', 'positions': []}
        with mock.patch.object(ra, 'read_account', return_value={}), \
             mock.patch.object(ra, 'merge_summary', side_effect=lambda summary, state, *args: summary), \
             mock.patch.object(ra.ls, 'build_snapshot', return_value=snapshot), \
             mock.patch.object(ra.ai_status, 'fresh_view', return_value=None), \
             mock.patch.object(ra.ls, 'parse_actions', return_value=[]), \
             mock.patch.object(ra.ls, 'build_fills', return_value={}), \
             mock.patch.object(ra.ls, 'build_trades', return_value={}), \
             mock.patch.object(ra.ls, 'checked', side_effect=lambda doc, label: json.dumps(doc)):
            self.assertTrue(feed.refresh_live())
        doc = json.loads(feed.get('/live.json'))
        block = doc['snapshot']['master_switch']
        self.assertEqual((block['master'], block['rev'], block['applied_state']), ('on', 3, 'applied'))
        self.assertTrue(block['modules']['ai_gate'])


if __name__ == '__main__':
    unittest.main()
