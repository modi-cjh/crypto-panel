"""15-MINUTE SCANS: the AI entry gate keeps its per-run limits (max_new, the model's order_count, GATE_MAX_CALLS) exactly as
before and adds a rolling 60-minute ceiling (approvals ≤ 2 × max_new, model calls ≤ 2 × GATE_MAX_CALLS = what the old :50 +
H:01:50 schedule allowed) plus a 60-minute decision cache (ai_supervisor gate_hourly.json). A fake clock drives
okx_demo_trader.Mirror runs at the signal run (~H:02) and okx-live.timer :11 / :26 / :41 / :56 with a fresh EntryGate per
run (= a fresh process) and the same state dict / memory file, like okx-live@run on the server.
No network: DeepSeek, the market and the news are injected."""
import json
import sys
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ai_supervisor as ai  # noqa: E402
import okx_demo_trader as odt  # noqa: E402
import test_okx_demo_trader as t  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent)); from ug111_legacy import setUpModule, tearDownModule  # noqa: E402,F401 UG-111: trend filter off for these older suites

CANDLE = datetime(2026, 11, 4, 1, 0, tzinfo=timezone.utc)          # signal candle / UTC hour 01
CANDLE_MS = int(CANDLE.timestamp() * 1000)
SCANS = [CANDLE + timedelta(minutes=m) for m in (2, 11, 26, 41, 56)]   # signal run + okx-live.timer
NEXT = [CANDLE + timedelta(hours=1, minutes=m) for m in (2, 11, 26)]
PRICES = {'BTC-USDT-SWAP': 70000.0, 'ETH-USDT-SWAP': 3500.0, 'SOL-USDT-SWAP': 150.0, 'XRP-USDT-SWAP': 1.25, 'DOGE-USDT-SWAP': .2}
STOPS = {'BTC-USDT-SWAP': 68600.0, 'ETH-USDT-SWAP': 3430.0, 'SOL-USDT-SWAP': 147.0, 'XRP-USDT-SWAP': 1.225, 'DOGE-USDT-SWAP': .196}
# synthetic coins for the multi-hour cadence comparison (no real names needed)
EXTRA = {f'C{i:02d}-USDT-SWAP': dict(ctVal='1', lotSz='0.01', minSz='0.01', tickSz='0.001', lever='50') for i in range(80)}
PRICES.update({i: 10.0 for i in EXTRA})
STOPS.update({i: 9.8 for i in EXTRA})
WIDE = dict(ai.gate_settings({}), max_open=200, max_side=200)        # only the counts under test can bind


def approve(order_count=3, ratio=.01, confidence=80):
    return {'decision': 'approve', 'confidence': confidence, 'reason_zh': '1 小时 +0.5%，顺势',
            'sizing': dict(order_count=order_count, leverage=5, contribution_ratio=ratio),
            'signal_quality': {'verdict': 'good', 'regime_match': 'match', 'note_zh': ''},
            'anomaly': {'level': 'none', 'note_zh': ''}, 'news': {'impact': 'none', 'risk': 'low', 'headlines_used': [], 'note_zh': ''}}


REJECT = {'decision': 'reject', 'confidence': 80, 'reason_zh': '逆势 4 小时 -3%'}


def sig(inst, opened=CANDLE_MS, side=1):
    return dict(strategy='evolved', side=side, entry=PRICES[inst], stop=STOPS[inst] if side == 1 else 2 * PRICES[inst] - STOPS[inst],
                tp=None, leverage=5, risk=.05, opened=opened)


class Server:
    """The live server between runs: the trader state, the gate memory folder and the exchange (opened positions stay)."""
    def __init__(self, answers, dry=False, prices=None, settings=None):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / 'ai_supervisor'
        self.state = dict(odt.new_state(), paused=False)
        self.answers, self.dry = answers, dry      # answers: inst -> answer dict, or callable(inst, n) -> answer
        self.prices = dict(PRICES, **(prices or {}))
        self.settings = settings or ai.gate_settings({})
        self.asked, self.positions, self.log = [], [], []
        self.news = {'items': []}

    def close(self):
        self.tmp.cleanup()

    def call(self, messages, key):
        cand = json.loads(messages[1]['content'].split('<untrusted>\n')[1].split('\n</untrusted>')[0])['candidate']
        inst = f"{cand['inst']}-USDT-SWAP" if not str(cand['inst']).endswith('SWAP') else cand['inst']
        self.asked.append(inst)
        ans = self.answers(inst, self.asked.count(inst)) if callable(self.answers) else self.answers[inst]
        return json.dumps(ans), {}

    def scan(self, now, signals):
        fake = t.FakeOKX(positions=self.positions, prices=self.prices, instruments=dict(t.SPECS, **EXTRA))
        m = odt.Mirror(fake, json.loads(json.dumps(self.state)) if self.dry else self.state, t.paper(**signals), now, self.dry)
        m.ai_gate = ai.EntryGate('k', settings=dict(self.settings), caller=self.call, folder=self.folder,
                                 market=lambda insts, deadline_s=0: {}, news=lambda folder, now: self.news,
                                 stats=lambda folder, now: {'nodes': {}},
                                 memory=self.folder / (ai.GATE_MEMORY_DRY if self.dry else ai.GATE_MEMORY))
        with mock.patch.object(odt, 'INSTRUMENTS', list(dict.fromkeys(odt.INSTRUMENTS + list(PRICES)))):
            m.run('run')
        for a in m.actions:                    # what was opened is held on the exchange in the next run
            if a['action'] == 'open' and not self.dry:
                self.positions.append(dict(instId=a['inst'], posSide='long' if a['side'] == 1 else 'short', pos=a['contracts'],
                                           avgPx=str(a['price']), markPx=str(a['price']), upl='0', mgnMode='cross', lever='5'))
                self.log.append((now, a['inst']))
        return m

    @staticmethod
    def opened(m):
        return [a['inst'] for a in m.actions if a['action'] == 'open']

    @staticmethod
    def reasons(m, inst):
        return [a.get('reason') for a in m.actions if a['action'] == 'skip' and a['inst'] == inst]

    def memory(self):
        return json.loads((self.folder / ai.GATE_MEMORY).read_text())


def max_in_60min(times):
    """Most entries in any window (t − 60 min, t] — the ceiling's own definition."""
    return max((sum(1 for u in times if t - timedelta(minutes=60) < u <= t) for t in times), default=0)


class PerRunLimitTests(unittest.TestCase):
    def test_act_then_magic_pattern_opens_at_the_next_scans_of_the_same_hour(self):
        # Today 01:01: ACT approved with order_count 1 and opened; MAGIC / INJ / H skipped ai_round_limit BEFORE any model
        # call. Before, MAGIC was asked and opened at 01:50 (same UTC hour). The never-reviewed candidates must be asked at a
        # later scan of the same hour, not wait for 02:00.
        srv = Server(lambda inst, n: approve(order_count=1))
        self.addCleanup(srv.close)
        insts = ['BTC-USDT-SWAP', 'ETH-USDT-SWAP', 'SOL-USDT-SWAP', 'XRP-USDT-SWAP']     # ACT, MAGIC, INJ, H
        signals = {i: sig(i) for i in insts}
        first = srv.scan(SCANS[0], signals)
        self.assertEqual(len(srv.opened(first)), 1)
        self.assertEqual(srv.asked, srv.opened(first))                   # only the opened one was sent to the model
        waiting = [i for i in insts if i not in srv.opened(first)]
        for i in waiting:
            self.assertEqual(srv.reasons(first, i), ['ai_round_limit'])
        self.assertEqual(srv.memory()['decisions'].keys(), {f'{srv.asked[0]}|{CANDLE_MS}'})   # no decision for the others
        opened = list(srv.opened(first))
        for now in SCANS[1:4]:                                           # 01:11 / 01:26 / 01:41: one more each (order_count 1)
            got = srv.opened(srv.scan(now, signals))
            self.assertEqual(len(got), 1)
            opened += got
        self.assertEqual(sorted(opened), sorted(insts))                  # every entry inside hour 01, none deferred to 02:00
        self.assertEqual(sorted(srv.asked), sorted(insts))               # each asked exactly once
        for now in SCANS[4:] + NEXT:                                     # nothing opens twice, nobody is asked again
            self.assertEqual(srv.opened(srv.scan(now, signals)), [])
        self.assertEqual(len(srv.asked), 4)
        self.assertEqual(len(srv.positions), 4)

    def test_deferred_approval_opens_at_a_later_scan_without_a_new_model_call(self):
        # The first candidate is approved with order_count 2, the second approved but with order_count 1 → this run's limit
        # is 1, so the second is approved-but-deferred. At the next scan it opens from the cached approval and sizing.
        srv = Server(lambda inst, n: approve(order_count=2 if not srv.asked[:-1] else 1, ratio=.015))
        self.addCleanup(srv.close)
        signals = {i: sig(i) for i in ('BTC-USDT-SWAP', 'ETH-USDT-SWAP')}
        first = srv.scan(SCANS[0], signals)
        self.assertEqual(len(srv.asked), 2)
        self.assertEqual(len(srv.opened(first)), 1)
        deferred = srv.asked[1]
        self.assertEqual(srv.reasons(first, deferred), ['ai_round_limit'])
        key = f'{deferred}|{CANDLE_MS}'
        self.assertEqual(srv.memory()['decisions'][key]['verdict'], 'deferred')
        second = srv.scan(SCANS[1], signals)
        self.assertEqual(srv.opened(second), [deferred])
        self.assertEqual(len(srv.asked), 2)                              # no duplicate model call
        op = next(a for a in second.actions if a['action'] == 'open')
        self.assertTrue(op['ai_cached'])
        self.assertEqual(op['ai_sizing_clamped'], dict(order_count=1, leverage=5, contribution_ratio=.015))
        self.assertEqual(srv.memory()['decisions'][key]['verdict'], 'approved')
        journal = [json.loads(x) for x in (srv.folder / 'journal.jsonl').read_text().splitlines()]
        self.assertFalse(journal[-1]['model_called'])
        for now in SCANS[2:] + NEXT:                                     # no duplicate order, no further call
            self.assertEqual(srv.opened(srv.scan(now, signals)), [])
        self.assertEqual(len(srv.asked), 2)
        self.assertEqual(len(srv.positions), 2)

    def test_cached_approval_rechecks_every_gate_at_that_moment(self):
        srv = Server(lambda inst, n: approve(order_count=2 if not srv.asked[:-1] else 1))
        self.addCleanup(srv.close)
        signals = {i: sig(i) for i in ('BTC-USDT-SWAP', 'ETH-USDT-SWAP')}
        srv.scan(SCANS[0], signals)
        deferred = srv.asked[1]
        srv.settings = dict(srv.settings, max_open=1)                     # max_open is reached now: the cached approval waits
        m = srv.scan(SCANS[1], signals)
        self.assertEqual((srv.opened(m), srv.reasons(m, deferred)), ([], ['ai_gate_max_open']))
        srv.settings = dict(srv.settings, max_open=6)
        srv.state['day_start'] = 5000 / .7                               # equity 5000 is below the 25 % daily stop line
        m = srv.scan(SCANS[2], signals)
        self.assertEqual(srv.opened(m), [])
        self.assertEqual(len(srv.asked), 2)

    def test_no_more_entries_than_the_old_cadence(self):
        # Three fresh signals every scan, the model always approves order_count 3 (= max_new). Old schedule (~H:02 and H:50):
        # ≤ 3 per run, ≤ 6 in any 60 minutes. The 15-minute schedule must stay within both.
        def simulate(minutes, hours=4):
            srv = Server(lambda inst, n: approve(order_count=3), settings=WIDE)
            self.addCleanup(srv.close)
            coins, signals = iter(EXTRA), {}
            for h in range(hours):
                for mnt in minutes:
                    now = CANDLE + timedelta(hours=h, minutes=mnt)
                    hour_ms = int((CANDLE + timedelta(hours=h)).timestamp() * 1000)
                    for _ in range(3):
                        c = next(coins)
                        signals[c] = sig(c, opened=hour_ms, side=1 if len(signals) % 2 else -1)
                    before = len(srv.log)
                    srv.scan(now, signals)
                    self.assertLessEqual(len(srv.log) - before, 3)                 # per run: max_new, as before
            return [u for u, _ in srv.log]
        with mock.patch.object(odt, 'SAME_SIDE_CAP', None):            # evolved mode (the live profile): no same-side risk cap
            old, new = simulate((2, 50)), simulate((2, 11, 26, 41, 56))
        self.assertEqual(max_in_60min(old), 6)
        self.assertLessEqual(max_in_60min(new), max_in_60min(old))
        self.assertEqual(max_in_60min(new), 2 * ai.GATE_DEFAULTS['max_new'][0])
        # across an hour boundary (H:56 then H+1:02) the ceiling is rolling, not reset at the full hour
        for t0 in new:
            self.assertLessEqual(sum(1 for u in new if t0 <= u < t0 + timedelta(minutes=60)), 6)
        self.assertEqual(len(old), 4 * 6)
        self.assertLessEqual(len(new), len(old))

    def test_ceiling_skip_happens_before_the_model(self):
        srv = Server(lambda inst, n: approve(), settings=WIDE)
        self.addCleanup(srv.close)
        srv.folder.mkdir(parents=True)
        stamps = [ai.iso(SCANS[0] - timedelta(minutes=m)) for m in (10, 20, 30, 40, 50, 59)]
        (srv.folder / ai.GATE_MEMORY).write_text(json.dumps(dict(approvals=stamps, calls=[], decisions={})))
        m = srv.scan(SCANS[0], {'BTC-USDT-SWAP': sig('BTC-USDT-SWAP')})
        self.assertEqual(srv.reasons(m, 'BTC-USDT-SWAP'), ['ai_gate_hourly_cap'])
        self.assertEqual(srv.asked, [])
        m = srv.scan(SCANS[1], {'BTC-USDT-SWAP': sig('BTC-USDT-SWAP')})   # 9 minutes later the oldest 2 have aged out
        self.assertEqual(srv.opened(m), ['BTC-USDT-SWAP'])


class DecisionCacheTests(unittest.TestCase):
    def test_rejection_is_reused_in_a_dry_run(self):
        srv = Server({'BTC-USDT-SWAP': REJECT}, dry=True)      # a dry run does not save state: only the cache remembers
        self.addCleanup(srv.close)
        signals = {'BTC-USDT-SWAP': sig('BTC-USDT-SWAP')}
        self.assertEqual(srv.reasons(srv.scan(SCANS[0], signals), 'BTC-USDT-SWAP'), ['ai_rejected'])
        srv.prices['BTC-USDT-SWAP'] = 70000.0 + 1400            # even a material change never reopens a rejection
        for now in SCANS[1:]:
            m = srv.scan(now, signals)
            self.assertEqual(srv.reasons(m, 'BTC-USDT-SWAP'), ['ai_rejected'])
            self.assertEqual(srv.opened(m), [])
            self.assertTrue(next(a for a in m.actions if a.get('reason') == 'ai_rejected')['ai_cached'])
        self.assertEqual(len(srv.asked), 1)
        self.assertTrue((srv.folder / ai.GATE_MEMORY_DRY).exists())
        self.assertFalse((srv.folder / ai.GATE_MEMORY).exists())   # a preview never touches the live budget

    def test_rejection_stays_final_in_live_state(self):
        srv = Server({'BTC-USDT-SWAP': REJECT})
        self.addCleanup(srv.close)
        signals = {'BTC-USDT-SWAP': sig('BTC-USDT-SWAP')}
        for now in SCANS + NEXT:
            self.assertEqual(srv.opened(srv.scan(now, signals)), [])
        self.assertEqual(len(srv.asked), 1)
        self.assertEqual(srv.state['mirrored'][f'BTC-USDT-SWAP|{CANDLE_MS}']['reason'], 'ai_rejected')

    def test_unchanged_inputs_reuse_material_change_reasks_at_most_twice(self):
        # contribution_ratio 0 = approved but nothing to open (ai_zero_ratio): the budget has room, only the cache stops a re-ask
        srv = Server(lambda inst, n: approve(ratio=0))
        self.addCleanup(srv.close)
        inst = 'BTC-USDT-SWAP'
        signals = {inst: sig(inst)}
        self.assertEqual(srv.reasons(srv.scan(SCANS[0], signals), inst), ['ai_zero_ratio'])
        m = srv.scan(SCANS[1], signals)                        # price unchanged: the cached approval, still ratio 0
        self.assertEqual(srv.reasons(m, inst), ['ai_zero_ratio'])
        self.assertTrue(m.actions[-1].get('ai_cached'))
        self.assertEqual(len(srv.asked), 1)
        srv.prices[inst] = 70000.0 + 0.3 * 1400                # +0.3R: not material
        srv.scan(SCANS[1] + timedelta(minutes=5), signals)
        self.assertEqual(len(srv.asked), 1)
        srv.prices[inst] = 70000.0 + 0.6 * 1400                # +0.6R since the last ask: asked again
        self.assertEqual(srv.reasons(srv.scan(SCANS[2], signals), inst), ['ai_zero_ratio'])
        self.assertEqual(len(srv.asked), 2)
        journal = [json.loads(x) for x in (srv.folder / 'journal.jsonl').read_text().splitlines()]
        self.assertIn('价格变动', journal[-1]['reask'])
        srv.prices[inst] = 70000.0 - 0.5 * 1400                # material again, but 2 calls in 60 minutes already
        m = srv.scan(SCANS[3], signals)
        self.assertEqual(srv.reasons(m, inst), ['ai_cached'])  # the stale approval is not used either
        self.assertEqual(len(srv.asked), 2)
        srv.scan(NEXT[0] + timedelta(minutes=5), signals)      # 60 minutes after the first call: asked again
        self.assertEqual(len(srv.asked), 3)

    def test_material_change_on_a_deferred_approval_reasks_and_a_rejection_wins(self):
        srv = Server(lambda inst, n: REJECT if n == 2 else approve(order_count=2 if not srv.asked[:-1] else 1))
        self.addCleanup(srv.close)
        signals = {i: sig(i) for i in ('BTC-USDT-SWAP', 'ETH-USDT-SWAP')}
        srv.scan(SCANS[0], signals)
        deferred = srv.asked[1]
        srv.prices[deferred] = PRICES[deferred] - 0.6 * (PRICES[deferred] - STOPS[deferred])   # 0.6R toward the stop
        m = srv.scan(SCANS[1], signals)
        self.assertEqual(srv.asked[2:], [deferred])                     # asked again, not reused
        self.assertEqual((srv.opened(m), srv.reasons(m, deferred)), ([], ['ai_rejected']))
        for now in SCANS[2:]:
            self.assertEqual(srv.opened(srv.scan(now, signals)), [])
        self.assertEqual(len(srv.asked), 3)

    def test_new_coin_headline_or_anomaly_change_is_material(self):
        prev = dict(px=100.0, stop=97.0, anomaly='none', news=['a'])
        self.assertIsNone(ai.gate_material_change(prev, dict(prev, px=101.0)))         # 0.33R
        self.assertIsNone(ai.gate_material_change(prev, dict(prev, anomaly='unknown')))
        self.assertIn('价格', ai.gate_material_change(prev, dict(prev, px=98.5)))       # 0.5R
        self.assertIn('止损', ai.gate_material_change(prev, dict(prev, stop=97.5)))
        self.assertIn('异动', ai.gate_material_change(prev, dict(prev, anomaly='warn')))
        self.assertIn('新闻', ai.gate_material_change(prev, dict(prev, news=['a', 'b'])))
        self.assertIsNone(ai.gate_material_change(prev, dict(prev, news=[])))           # a headline ageing out is not new
        self.assertIsNotNone(ai.gate_material_change(dict(prev, px=None), prev))       # unknown = ask

    def test_new_headline_reasks_a_deferred_approval(self):
        srv = Server(lambda inst, n: approve(order_count=2 if not srv.asked[:-1] else 1))
        self.addCleanup(srv.close)
        signals = {i: sig(i) for i in ('BTC-USDT-SWAP', 'ETH-USDT-SWAP')}
        srv.scan(SCANS[0], signals)
        deferred = srv.asked[1]
        coin = deferred.split('-')[0]
        srv.news = {'items': [dict(title=f'{coin} ETF news')]}
        m = srv.scan(SCANS[1], signals)
        self.assertEqual(srv.asked[2:], [deferred])
        self.assertEqual(srv.opened(m), [deferred])
        self.assertNotIn('ai_cached', next(a for a in m.actions if a['action'] == 'open'))

    def test_gate_inputs_only_keep_headlines_about_the_coin(self):
        feed = {'source': 'news.json', 'pool': [dict(id='1', title='x', coins=['SOL']), dict(id='2', title='y', coins=['BTC'])]}
        self.assertEqual(ai.gate_inputs('SOL-USDT-SWAP', {'stop': 97}, 100, {'news': feed, 'anomaly': {'level': 'warn'}}),
                         dict(px=100.0, stop=97.0, anomaly='warn', news=['1']))
        rss = {'items': [dict(title='H token surges'), dict(title='24 h volume high'), dict(title='Bitcoin ETF')]}
        self.assertEqual(ai.gate_inputs('H-USDT-SWAP', {'stop': 1}, 2, {'news': rss})['news'], ['H token surges'])

    def test_rolling_call_cap_and_old_entries(self):
        srv = Server(lambda inst, n: approve())
        self.addCleanup(srv.close)
        srv.folder.mkdir(parents=True)
        path = srv.folder / ai.GATE_MEMORY
        calls = [ai.iso(SCANS[2] - timedelta(minutes=1 + m)) for m in range(ai.GATE_MAX_CALLS_HOUR)]
        path.write_text(json.dumps(dict(approvals=[], calls=calls, decisions={})))
        m = srv.scan(SCANS[2], {'BTC-USDT-SWAP': sig('BTC-USDT-SWAP')})
        self.assertEqual(srv.reasons(m, 'BTC-USDT-SWAP'), ['ai_unavailable'])
        self.assertEqual(srv.asked, [])
        old = [ai.iso(SCANS[2] - timedelta(minutes=61 + m)) for m in range(20)]   # older than 60 minutes: ignored
        path.write_text(json.dumps(dict(approvals=old, calls=old, decisions={})))
        self.assertEqual(srv.opened(srv.scan(SCANS[2], {'BTC-USDT-SWAP': sig('BTC-USDT-SWAP')})), ['BTC-USDT-SWAP'])
        doc = json.loads(path.read_text())
        self.assertEqual((len(doc['approvals']), len(doc['calls'])), (1, 1))     # pruned on save

    def test_older_file_format_is_a_fresh_window(self):
        srv = Server(lambda inst, n: approve())
        self.addCleanup(srv.close)
        srv.folder.mkdir(parents=True)
        (srv.folder / ai.GATE_MEMORY).write_text(json.dumps(dict(hour='2026-11-04T01', approved=3, round_limit=0, calls=99, decisions=[])))
        self.assertEqual(srv.opened(srv.scan(SCANS[0], {'BTC-USDT-SWAP': sig('BTC-USDT-SWAP')})), ['BTC-USDT-SWAP'])

    def test_from_env_keeps_dry_and_live_files_apart(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(ai.EntryGate.from_env(Path(d)).memory.name, ai.GATE_MEMORY)
            self.assertEqual(ai.EntryGate.from_env(Path(d), dry=True).memory.name, ai.GATE_MEMORY_DRY)


class ScheduleTests(unittest.TestCase):
    """deploy/live timers: the trader every 15 minutes, clear of the signal run (H:01:30 – H:09:30 watchdog), news (:20) and AI status (:55)."""
    def test_trader_timer_minutes(self):
        root = Path(__file__).resolve().parents[1] / 'deploy' / 'live'
        text = (root / 'okx-live.timer').read_text()
        cal = [l.split('=', 1)[1].strip() for l in text.splitlines() if l.startswith('OnCalendar=')]
        self.assertEqual(cal, ['*-*-* *:11,26,41,56:00 UTC'])
        self.assertIn('OnSuccess=okx-live@run.service', (root / 'okx-signals.service').read_text())
        self.assertIn('OnFailure=okx-live@run.service', (root / 'okx-signals.service').read_text())


if __name__ == '__main__':
    unittest.main()
