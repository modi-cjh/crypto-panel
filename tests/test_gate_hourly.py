"""15-MINUTE SCANS: the AI entry gate's limits and decisions are kept per UTC hour across runs (ai_supervisor
gate_hourly.json). A fake clock drives okx_demo_trader.Mirror runs at :06 / :21 / :36 / :51 (plus the next hour) with a
fresh EntryGate per run (= a fresh process) and the same state dict / memory file, like okx-live@run on the server.
No network: DeepSeek, the market and the news are injected."""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ai_supervisor as ai  # noqa: E402
import okx_demo_trader as odt  # noqa: E402
import test_okx_demo_trader as t  # noqa: E402

CANDLE = datetime(2026, 11, 4, 1, 0, tzinfo=timezone.utc)          # signal candle / UTC hour 01
CANDLE_MS = int(CANDLE.timestamp() * 1000)
SCANS = [CANDLE + timedelta(minutes=m) for m in (6, 21, 36, 51)]  # okx-live.timer
NEXT = [CANDLE + timedelta(hours=1, minutes=m) for m in (2, 6, 21)]   # H:01:50 signal run, then the timer
PRICES = {'BTC-USDT-SWAP': 70000.0, 'ETH-USDT-SWAP': 3500.0, 'SOL-USDT-SWAP': 150.0, 'XRP-USDT-SWAP': 1.25, 'DOGE-USDT-SWAP': .2}
STOPS = {'BTC-USDT-SWAP': 68600.0, 'ETH-USDT-SWAP': 3430.0, 'SOL-USDT-SWAP': 147.0, 'XRP-USDT-SWAP': 1.225, 'DOGE-USDT-SWAP': .196}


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
    def __init__(self, answers, dry=False, prices=None):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / 'ai_supervisor'
        self.state = dict(odt.new_state(), paused=False)
        self.answers, self.dry = answers, dry      # answers: inst -> answer dict, or callable(inst, n) -> answer
        self.prices = dict(PRICES, **(prices or {}))
        self.asked, self.positions = [], []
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
        fake = t.FakeOKX(positions=self.positions, prices=self.prices)
        m = odt.Mirror(fake, json.loads(json.dumps(self.state)) if self.dry else self.state, t.paper(**signals), now, self.dry)
        m.ai_gate = ai.EntryGate('k', settings=ai.gate_settings({}), caller=self.call, folder=self.folder,
                                 market=lambda insts, deadline_s=0: {}, news=lambda folder, now: self.news,
                                 stats=lambda folder, now: {'nodes': {}},
                                 memory=self.folder / (ai.GATE_MEMORY_DRY if self.dry else ai.GATE_MEMORY))
        m.run('run')
        for a in m.actions:                    # what was opened is held on the exchange in the next run
            if a['action'] == 'open' and not self.dry:
                self.positions.append(dict(instId=a['inst'], posSide='long' if a['side'] == 1 else 'short', pos=a['contracts'],
                                           avgPx=str(a['price']), markPx=str(a['price']), upl='0', mgnMode='cross', lever='5'))
        return m

    @staticmethod
    def opened(m):
        return [a['inst'] for a in m.actions if a['action'] == 'open']

    @staticmethod
    def reasons(m, inst):
        return [a.get('reason') for a in m.actions if a['action'] == 'skip' and a['inst'] == inst]


class HourlyRoundLimitTests(unittest.TestCase):
    def test_deferred_candidate_is_not_asked_again_within_the_candle_and_asked_once_next_hour(self):
        # Today's INJ / H case: BTC approved with order_count 2, ETH approved but the model's order_count 1 defers it.
        answers = {'BTC-USDT-SWAP': approve(order_count=2), 'ETH-USDT-SWAP': approve(order_count=1)}
        srv = Server(answers)
        self.addCleanup(srv.close)
        signals = {i: sig(i) for i in ('BTC-USDT-SWAP', 'ETH-USDT-SWAP')}
        first = srv.scan(SCANS[0], signals)
        self.assertEqual(srv.opened(first), ['BTC-USDT-SWAP'])
        self.assertIn('ai_round_limit', srv.reasons(first, 'ETH-USDT-SWAP'))
        self.assertEqual(srv.asked, ['BTC-USDT-SWAP', 'ETH-USDT-SWAP'])
        for now in SCANS[1:]:                                  # :21 :36 :51 — same candle: no model call, no order
            m = srv.scan(now, signals)
            self.assertEqual(srv.opened(m), [])
            self.assertEqual(srv.reasons(m, 'ETH-USDT-SWAP'), ['ai_round_limit'])
        self.assertEqual(len(srv.asked), 2)
        doc = json.loads((srv.folder / ai.GATE_MEMORY).read_text())
        self.assertEqual((doc['hour'], doc['approved'], doc['round_limit'], doc['calls']), ('2026-11-04T01', 1, 1, 2))
        self.assertEqual(doc['decisions'][f'ETH-USDT-SWAP|{CANDLE_MS}']['verdict'], 'deferred')
        # next candle / UTC hour: a fresh budget, ETH is asked exactly once more and opens
        srv.answers = {'ETH-USDT-SWAP': approve(order_count=1)}
        m = srv.scan(NEXT[0], signals)
        self.assertEqual(srv.opened(m), ['ETH-USDT-SWAP'])
        for now in NEXT[1:]:
            self.assertEqual(srv.opened(srv.scan(now, signals)), [])
        self.assertEqual(srv.asked, ['BTC-USDT-SWAP', 'ETH-USDT-SWAP', 'ETH-USDT-SWAP'])

    def test_max_new_counts_the_whole_hour_not_each_run(self):
        srv = Server(lambda inst, n: approve(order_count=3))
        self.addCleanup(srv.close)
        a = {i: sig(i) for i in ('BTC-USDT-SWAP', 'ETH-USDT-SWAP')}
        self.assertEqual(srv.opened(srv.scan(SCANS[0], a)), ['BTC-USDT-SWAP', 'ETH-USDT-SWAP'])
        later = dict(a, **{i: sig(i, opened=CANDLE_MS + 15 * 60_000, side=-1) for i in ('SOL-USDT-SWAP', 'XRP-USDT-SWAP')})
        m = srv.scan(SCANS[1], later)                          # two new signals, room for one more this hour (max_new 3)
        self.assertEqual(len(srv.opened(m)), 1)
        self.assertIn('ai_gate_max_new', [r for i in ('SOL-USDT-SWAP', 'XRP-USDT-SWAP') for r in srv.reasons(m, i)])
        for now in SCANS[2:]:
            self.assertEqual(srv.opened(srv.scan(now, later)), [])
        self.assertEqual(len(srv.asked), 3)                    # the skipped one was never sent to the model this hour
        total = sum(len(srv.opened(srv.scan(now, later))) for now in NEXT)
        self.assertEqual(total, 1)                             # next hour: the remaining signal opens once
        self.assertEqual(len(srv.asked), 4)

    def test_hourly_entries_never_exceed_one_run_of_before(self):
        # Five fresh signals arrive one per scan; before, every run could approve max_new (3). Now: 3 in the hour.
        srv = Server(lambda inst, n: approve(order_count=3))
        self.addCleanup(srv.close)
        insts = ['BTC-USDT-SWAP', 'ETH-USDT-SWAP', 'SOL-USDT-SWAP', 'XRP-USDT-SWAP']
        signals, opened = {}, []
        for k, now in enumerate(SCANS):
            signals[insts[k]] = sig(insts[k], opened=CANDLE_MS + k * 15 * 60_000, side=1 if k % 2 else -1)
            opened += srv.opened(srv.scan(now, signals))
        self.assertEqual(len(opened), 3)
        self.assertLessEqual(len(srv.asked), 3)


class DecisionCacheTests(unittest.TestCase):
    def test_rejection_is_reused_within_the_hour_in_a_dry_run(self):
        srv = Server({'BTC-USDT-SWAP': REJECT}, dry=True)      # a dry run does not save state: only the cache remembers
        self.addCleanup(srv.close)
        signals = {'BTC-USDT-SWAP': sig('BTC-USDT-SWAP')}
        self.assertEqual(srv.reasons(srv.scan(SCANS[0], signals), 'BTC-USDT-SWAP'), ['ai_rejected'])
        for now in SCANS[1:]:
            m = srv.scan(now, signals)
            self.assertEqual(srv.reasons(m, 'BTC-USDT-SWAP'), ['ai_rejected'])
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

    def test_unchanged_inputs_reuse_material_change_reasks_at_most_twice_an_hour(self):
        # contribution_ratio 0 = approved but nothing to open (ai_zero_ratio): the budget has room, only the cache stops a re-ask
        srv = Server(lambda inst, n: approve(ratio=0))
        self.addCleanup(srv.close)
        inst = 'BTC-USDT-SWAP'
        signals = {inst: sig(inst)}
        self.assertEqual(srv.reasons(srv.scan(SCANS[0], signals), inst), ['ai_zero_ratio'])
        m = srv.scan(SCANS[1], signals)                        # price unchanged
        self.assertEqual(srv.reasons(m, inst), ['ai_cached'])
        self.assertEqual(len(srv.asked), 1)
        srv.prices[inst] = 70000.0 + 0.3 * 1400                # +0.3R: not material
        self.assertEqual(srv.reasons(srv.scan(SCANS[1] + timedelta(minutes=5), signals), inst), ['ai_cached'])
        self.assertEqual(len(srv.asked), 1)
        srv.prices[inst] = 70000.0 + 0.6 * 1400                # +0.6R since the last ask: asked again
        self.assertEqual(srv.reasons(srv.scan(SCANS[2], signals), inst), ['ai_zero_ratio'])
        self.assertEqual(len(srv.asked), 2)
        journal = [json.loads(x) for x in (srv.folder / 'journal.jsonl').read_text().splitlines()]
        self.assertIn('价格变动', journal[-1]['reask'])
        srv.prices[inst] = 70000.0 - 0.5 * 1400                # material again, but 2 calls this hour already
        m = srv.scan(SCANS[3], signals)
        self.assertEqual(srv.reasons(m, inst), ['ai_cached'])
        self.assertEqual(len(srv.asked), 2)
        srv.scan(NEXT[0], signals)                             # next hour: asked again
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

    def test_gate_inputs_only_keep_headlines_about_the_coin(self):
        feed = {'source': 'news.json', 'pool': [dict(id='1', title='x', coins=['SOL']), dict(id='2', title='y', coins=['BTC'])]}
        self.assertEqual(ai.gate_inputs('SOL-USDT-SWAP', {'stop': 97}, 100, {'news': feed, 'anomaly': {'level': 'warn'}}),
                         dict(px=100.0, stop=97.0, anomaly='warn', news=['1']))
        rss = {'items': [dict(title='H token surges'), dict(title='24 h volume high'), dict(title='Bitcoin ETF')]}
        self.assertEqual(ai.gate_inputs('H-USDT-SWAP', {'stop': 1}, 2, {'news': rss})['news'], ['H token surges'])

    def test_hourly_call_cap_and_a_file_from_another_hour(self):
        srv = Server(lambda inst, n: approve())
        self.addCleanup(srv.close)
        srv.folder.mkdir(parents=True)
        path = srv.folder / ai.GATE_MEMORY
        path.write_text(json.dumps(dict(hour='2026-11-04T01', approved=0, round_limit=None, calls=ai.GATE_MAX_CALLS_HOUR, decisions={})))
        m = srv.scan(SCANS[2], {'BTC-USDT-SWAP': sig('BTC-USDT-SWAP')})
        self.assertEqual(srv.reasons(m, 'BTC-USDT-SWAP'), ['ai_unavailable'])
        self.assertEqual(srv.asked, [])
        path.write_text(json.dumps(dict(hour='2026-11-04T00', approved=3, round_limit=0, calls=99, decisions={})))
        self.assertEqual(srv.opened(srv.scan(SCANS[3], {'BTC-USDT-SWAP': sig('BTC-USDT-SWAP')})), ['BTC-USDT-SWAP'])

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
