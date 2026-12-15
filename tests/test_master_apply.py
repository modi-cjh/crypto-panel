"""Instant master-switch apply (tools/master_apply.py) and the fresh master view served by the read API."""
import fcntl
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import live_readapi as ra  # noqa: E402
import master_apply as ma  # noqa: E402


def write(path, value):
    Path(path).write_text(json.dumps(value), encoding='utf-8')


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.data = root / 'data'
        (self.data / 'okx_live').mkdir(parents=True)
        self.state = self.data / 'okx_live' / 'state.json'
        self.summary = self.data / 'okx_live' / 'summary.json'
        self.switch = root / 'master_switch.json'
        write(self.state, {'mode': 'live', 'paused': True, 'halted': False,
                           'master_switch_applied': 'off', 'master_switch_applied_rev': 1})
        write(self.summary, {'paused': True, 'master_switch': {'master': 'off', 'rev': 1, 'transition': False}})

    def tearDown(self):
        self.tmp.cleanup()

    def set_switch(self, master, rev):
        write(self.switch, {'master': master, 'rev': rev, 'changed_at': '2026-12-15T00:00:00Z', 'source': 'dashboard'})

    def apply(self, **kw):
        return ma.apply_now(self.data, self.switch, **kw)

    def test_on_then_off_apply_immediately_and_repeat_is_noop(self):
        self.set_switch('on', 2)
        r = self.apply()
        st = json.loads(self.state.read_text())
        self.assertFalse(st['paused'])
        self.assertEqual((st['master_switch_applied'], st['master_switch_applied_rev']), ('on', 2))
        self.assertTrue(r['state_changed'])
        sm = json.loads(self.summary.read_text())
        self.assertFalse(sm['paused'])
        self.assertEqual(sm['master_switch']['applied_rev'], 2)
        before = (self.state.read_bytes(), self.summary.read_bytes())
        r = self.apply()
        self.assertFalse(r['state_changed'] or r['summary_changed'])
        self.assertEqual(before, (self.state.read_bytes(), self.summary.read_bytes()))
        self.set_switch('off', 3)
        self.apply()
        st = json.loads(self.state.read_text())
        self.assertTrue(st['paused'])
        self.assertEqual(st['master_switch_applied_rev'], 3)

    def test_invalid_switch_fails_closed(self):
        self.set_switch('on', 2)
        self.apply()
        self.switch.write_text('{broken', encoding='utf-8')
        self.apply()
        self.assertTrue(json.loads(self.state.read_text())['paused'])

    def test_waits_for_trader_lock_then_applies(self):
        self.set_switch('on', 2)
        lock = open(self.data / '.trader.lock', 'a+')
        fcntl.flock(lock, fcntl.LOCK_EX)
        done = []
        t = threading.Thread(target=lambda: done.append(self.apply(wait_s=10)))
        t.start()
        time.sleep(0.5)
        self.assertTrue(json.loads(self.state.read_text())['paused'])   # not applied while the trader holds the lock
        # the trader run finishes and writes its own (older) state
        write(self.state, {'mode': 'live', 'paused': True, 'halted': False,
                           'master_switch_applied': 'off', 'master_switch_applied_rev': 1})
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()
        t.join(10)
        st = json.loads(self.state.read_text())
        self.assertFalse(st['paused'])
        self.assertEqual(st['master_switch_applied_rev'], 2)

    def test_lock_timeout_leaves_state_alone(self):
        self.set_switch('on', 2)
        lock = open(self.data / '.trader.lock', 'a+')
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with self.assertRaises(SystemExit):
                self.apply(wait_s=0.3)
        finally:
            lock.close()
        self.assertTrue(json.loads(self.state.read_text())['paused'])

    def test_refuses_non_live_state(self):
        write(self.state, {'mode': 'demo', 'paused': True})
        self.set_switch('on', 2)
        with self.assertRaises(SystemExit):
            self.apply()


class FreshViewTests(unittest.TestCase):
    def test_live_json_reflects_state_applied_without_waiting_for_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / 'okx_live'
            data.mkdir()
            switch = root / 'master_switch.json'
            write(switch, {'master': 'on', 'rev': 5, 'changed_at': '2026-12-15T00:00:00Z', 'source': 'dashboard'})
            write(data / 'state.json', {'mode': 'live', 'paused': True, 'master_switch_applied': 'off',
                                        'master_switch_applied_rev': 4})
            write(data / 'summary.json', {'paused': True, 'master_switch': {'applied_rev': 4}})
            feed = ra.Feed(data, client=None, control_file=switch)
            cached = json.dumps({'snapshot': {'paused': True, 'master_switch': {
                'master': 'off', 'rev': 4, 'applied_rev': 4, 'applied_state': 'applied'}}}).encode()
            doc = json.loads(feed.fresh_master(cached))
            self.assertEqual(doc['snapshot']['master_switch']['master'], 'on')
            self.assertEqual(doc['snapshot']['master_switch']['applied_state'], 'pending')
            write(data / 'state.json', {'mode': 'live', 'paused': False, 'master_switch_applied': 'on',
                                        'master_switch_applied_rev': 5})
            doc = json.loads(feed.fresh_master(cached))
            self.assertEqual(doc['snapshot']['master_switch']['applied_state'], 'applied')
            self.assertEqual(doc['snapshot']['master_switch']['applied_rev'], 5)
            self.assertFalse(doc['snapshot']['paused'])
            self.assertIsNone(feed.fresh_master(None))


if __name__ == '__main__':
    unittest.main()
