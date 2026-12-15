"""25 % HARD DAILY STOP (20 % in PR #126) + DEEPSEEK SIZING (order count / leverage / contribution ratio, clamped, fail closed) +
STRATEGY EVOLUTION LOG. No network."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ai_supervisor as ai  # noqa: E402
import okx_demo_trader as odt  # noqa: E402
import strategy_evolution as sev  # noqa: E402
import test_okx_demo_trader as t  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent)); from ug111_legacy import setUpModule, tearDownModule  # noqa: E402,F401 UG-111: trend filter off for these older suites

BTC, XRP = 'BTC-USDT-SWAP', 'XRP-USDT-SWAP'
DAY = odt.local_day(t.NOW)


def answer(**sizing):
    s = dict(order_count=3, leverage=5, contribution_ratio=.02)
    s.update(sizing)
    return {'decision': 'approve', 'confidence': 80, 'reason_zh': 'BTC 1 小时 +1.2%，顺势', 'sizing': s}


def orders(fake):
    return [b for q, b in fake.posts if q == '/api/v5/trade/order']


class HardDailyStopTests(unittest.TestCase):
    def test_threshold_just_below_at_above(self):
        self.assertEqual(odt.HARD_DAILY_STOP, .25); self.assertEqual(ai.HARD_DAILY_STOP, odt.HARD_DAILY_STOP)
        self.assertFalse(odt.daily_stop_hit(750.01, 1000))     # loss 24.999 %
        self.assertTrue(odt.daily_stop_hit(750.0, 1000))       # exactly 25 %
        self.assertTrue(odt.daily_stop_hit(749.99, 1000))      # beyond
        self.assertFalse(odt.daily_stop_hit(800.0, 1000))      # 20 % no longer stops
        self.assertTrue(odt.daily_stop_hit(696.3365 * .75, 696.3365))
        self.assertFalse(odt.daily_stop_hit(560, None))
        self.assertFalse(odt.daily_stop_hit(560, 0))

    def run_at(self, day_start, equity=5000, gate=None, sig=None):
        fake = t.FakeOKX(equity=equity)
        state = dict(odt.new_state(), paused=False, day=DAY, day_start=day_start)
        m = odt.Mirror(fake, state, t.paper(**(sig or {BTC: t.long_btc()})), t.NOW, False)
        if gate is not None:
            m.ai_gate = gate
        with mock.patch.object(odt, 'DAILY_HALT', odt.EVOLVED_DAILY_HALT):    # the live (evolved) halt; legacy profile is 10 %
            m.run('run')
        return m, state, fake

    def test_run_halts_at_twenty_five_percent_not_before(self):
        m, state, fake = self.run_at(6666)                    # 5000 / 6666 = −24.99 %
        self.assertFalse(state['halted']); self.assertEqual(len(orders(fake)), 1)
        m, state, fake = self.run_at(6666.666666666667)       # exactly −25 %
        self.assertTrue(state['halted']); self.assertEqual(orders(fake), [])
        self.assertIn('daily_halt', [a['action'] for a in m.actions])

    def test_open_refuses_after_any_ai_decision(self):
        """A gate that approves everything with huge numbers still cannot send an order at the stop (checked in open())."""
        class Yes:
            approved, rejected, cfg, last = 0, 0, ai.gate_settings({}), {}
            sizing = dict(order_count=99, leverage=999, contribution_ratio=5.0)
            def review(self, *a, **k):
                return True
            def size_contracts(self, contracts, *a, **k):
                return contracts
            def cap_contracts(self, contracts, *a, **k):
                return contracts
        fake = t.FakeOKX(equity=5000)
        m = odt.Mirror(fake, dict(odt.new_state(), paused=False, day=DAY, day_start=5000 / .75), t.paper(), t.NOW, False)
        m.load(); m.ai_gate = Yes()
        m.open(f'{BTC}|1', BTC, t.long_btc())
        self.assertEqual(fake.posts, [])
        self.assertEqual(m.actions[-1]['reason'], 'daily_hard_stop')
        m.s['day_start'] = 6666.0                             # just above the line: the same gate goes through, leverage clamped to 20
        m.open(f'{BTC}|2', BTC, t.long_btc())
        lev = [b for q, b in fake.posts if q == '/api/v5/account/set-leverage']
        self.assertEqual(lev[0]['lever'], '20'); self.assertEqual(len(orders(fake)), 1)


class SizingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.asked = []

    def tearDown(self):
        self.tmp.cleanup()

    def gate(self, reply):
        def call(messages, k):
            self.asked.append(messages)
            return (reply if isinstance(reply, str) else json.dumps(reply)), {'prompt_tokens': 1}
        return ai.EntryGate('k', settings=ai.gate_settings({}), caller=call, folder=self.tmp.name, market=lambda insts, deadline_s=0: {},
                            news=lambda folder, now: {'items': []}, stats=lambda folder, now: {'nodes': {}})

    def go(self, gate, sig=None, fake=None, day_start=None):
        fake = fake or t.FakeOKX()
        state = dict(odt.new_state(), paused=False, **({'day': DAY, 'day_start': day_start} if day_start else {}))
        m = odt.Mirror(fake, state, t.paper(**(sig or {BTC: t.long_btc()})), t.NOW, False)
        m.ai_gate = gate
        m.run('run')
        return m, state, fake

    def journal(self):
        return [json.loads(x) for x in (Path(self.tmp.name) / 'journal.jsonl').read_text().splitlines()]

    def test_parse_sizing_rejects_malformed(self):
        self.assertEqual(ai.parse_sizing(answer()), dict(order_count=3, leverage=5, contribution_ratio=.02))
        for bad in ({}, {'sizing': None}, {'sizing': {'order_count': 1, 'leverage': 5}},
                    answer(leverage='5'), answer(order_count=True), answer(contribution_ratio=float('nan')),
                    answer(leverage=float('inf')), 'text'):
            self.assertIsNone(ai.parse_sizing(bad), bad)

    def test_clamp_out_of_range(self):
        c, notes = ai.clamp_sizing(dict(order_count=9, leverage=50, contribution_ratio=.5), 3, 10, .02)
        self.assertEqual(c, dict(order_count=3, leverage=10, contribution_ratio=.02)); self.assertEqual(len(notes), 3)
        c, _ = ai.clamp_sizing(dict(order_count=-2, leverage=0, contribution_ratio=-.1), 3, 100, .02)
        self.assertEqual(c, dict(order_count=0, leverage=1, contribution_ratio=0.0))
        c, notes = ai.clamp_sizing(dict(order_count=2, leverage=7, contribution_ratio=.01), 3, 100, .02)
        self.assertEqual((c, notes), (dict(order_count=2, leverage=7, contribution_ratio=.01), []))
        self.assertEqual(ai.clamp_sizing(dict(order_count=1, leverage=50, contribution_ratio=.01), 3, None, .02)[0]['leverage'], 20)

    def test_out_of_range_numbers_are_clamped_in_the_order(self):
        specs = dict(t.SPECS, **{BTC: dict(t.SPECS[BTC], lever='10')})
        with mock.patch.object(odt, 'RISK', .05):
            m, _, fake = self.go(self.gate(answer(order_count=9, leverage=50, contribution_ratio=.5)), fake=t.FakeOKX(instruments=specs))
        o = next(a for a in m.actions if a['action'] == 'open')
        self.assertEqual(o['leverage'], 10)                                   # ≤ OKX cap 10
        self.assertLessEqual(o['risk_usdt'], .04 * 5000 + 1e-6)               # ratio 0.5 → 0.04 (gate cap 4 % since 2026-12-15)
        self.assertEqual(o['ai_sizing_model'], dict(order_count=9, leverage=50, contribution_ratio=.5))
        self.assertEqual(o['ai_sizing_clamped'], dict(order_count=3, leverage=10, contribution_ratio=.04))
        self.assertEqual(o['ai_used']['leverage'], 10)
        row = self.journal()[-1]
        self.assertEqual(row['sizing']['clamped']['leverage'], 10); self.assertEqual(row['sizing']['model']['leverage'], 50)
        lev = [b for q, b in fake.posts if q == '/api/v5/account/set-leverage']
        self.assertEqual(lev[0]['lever'], '10')

    def test_smaller_ratio_makes_a_smaller_order(self):
        with mock.patch.object(odt, 'RISK', .05):
            m, _, _ = self.go(self.gate(answer(contribution_ratio=.005, leverage=3)))
        o = next(a for a in m.actions if a['action'] == 'open')
        self.assertAlmostEqual(o['risk_usdt'], 25, delta=1.5)                 # 0.5 % of 5000
        self.assertEqual(o['leverage'], 3)

    def test_fail_closed_on_bad_or_missing_numbers(self):
        for reply in ('{not json', answer(leverage='lots'), {k: v for k, v in answer().items() if k != 'sizing'}):
            m, state, fake = self.go(self.gate(reply))
            self.assertEqual(orders(fake), [], reply)
            self.assertIn('ai_unavailable', [a.get('reason') for a in m.actions])
            self.assertEqual(state['mirrored'], {})                           # asked again next run

    def test_order_count_limits_the_round(self):
        sig = {BTC: t.long_btc(), XRP: dict(strategy='x', side=1, entry=1.25, stop=1.225, tp=None, leverage=10, opened=t.NOW_MS - 20 * 60_000)}
        m, _, fake = self.go(self.gate(answer(order_count=1)), sig=sig)
        self.assertEqual(len(orders(fake)), 1)
        self.assertIn('ai_round_limit', [a.get('reason') for a in m.actions])
        self.assertEqual(len(self.asked), 1)
        data = json.loads(self.asked[0][1]['content'].split('<untrusted>\n')[1].split('\n</untrusted>')[0])
        self.assertEqual(len(data['round']['candidates']), 2)
        self.assertEqual(data['limits']['leverage_max'], 20); self.assertEqual(data['limits']['risk_cap'], .04)
        m, _, fake = self.go(self.gate(answer(order_count=0)), sig=sig)
        self.assertEqual(orders(fake), [])

    def test_room_to_daily_stop_caps_the_risk(self):
        with mock.patch.object(odt, 'RISK', .05), mock.patch.object(odt, 'DAILY_HALT', .25):   # day_start 6610: room = 5000 − 4957.5 = 42.5 USDT
            m, _, _ = self.go(self.gate(answer()), day_start=6610.0)
        o = next(a for a in m.actions if a['action'] == 'open')
        self.assertLessEqual(o['risk_usdt'], 42.5 + 1e-6)
        data = json.loads(self.asked[0][1]['content'].split('<untrusted>\n')[1].split('\n</untrusted>')[0])
        self.assertEqual(data['account']['room_to_daily_stop_usdt'], 42.5)
        self.assertEqual(data['limits']['daily_stop_pct'], 25)
        self.assertEqual(data['account']['day_start'], 6610.0)

    def test_prompt_defines_the_schema(self):
        for word in ('order_count', 'leverage', 'contribution_ratio', 'limits.max_new', 'limits.risk_cap', '25%', 'limits.daily_stop_pct', 'manual_positions'):
            self.assertIn(word, ai.GATE_SYSTEM)


class StrategyEvolutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / sev.FILE_NAME

    def tearDown(self):
        self.tmp.cleanup()

    def test_record_runs_and_rollover(self):
        acts = [dict(action='open', ts='a', inst=BTC, side=1, risk_usdt=10, ai_confidence=80,
                     ai_sizing_model=dict(order_count=2, leverage=30, contribution_ratio=.03),
                     ai_sizing_clamped=dict(order_count=2, leverage=20, contribution_ratio=.02), ai_used=dict(leverage=20, contribution_ratio=.015)),
                dict(action='close', ts='b', inst=XRP, pnl=5.0), dict(action='closed_on_exchange', ts='c', inst='SOL', pnl=-2.0),
                dict(action='open', ts='d', inst='X', dry_run=True)]
        params = sev.live_params(ai.gate_settings({}), paused=True, model='m')
        sev.record_run(self.path, '2026-12-15', t.NOW, 700.0, 696.3365, acts, gate_stats=dict(approved=1, rejected=2), params=params)
        sev.record_run(self.path, '2026-12-15', t.NOW, 550.0, 696.3365, [dict(action='daily_halt', ts='z', equity=550.0, day_start=696.3365)])
        doc = sev.load(self.path)
        d = doc['days'][0]
        self.assertEqual((d['trades_opened'], d['trades_closed'], d['wins'], d['losses'], d['win_rate']), (1, 2, 1, 1, .5))
        self.assertEqual((d['gate_approved'], d['gate_rejected'], d['runs']), (1, 2, 2))
        self.assertEqual(d['avg']['clamped']['leverage'], 20); self.assertEqual(d['avg']['model']['leverage'], 30)
        self.assertEqual(d['daily_stop'], dict(fired=True, at='z', equity=550.0, day_start=696.3365, limit=.25))
        self.assertAlmostEqual(d['pnl_pct'], (550 - 696.3365) / 696.3365 * 100, places=3)
        self.assertEqual(doc['current_params']['daily_stop'], .25); self.assertEqual(doc['current_params']['max_new'], 3)
        sev.record_run(self.path, '2026-12-16', t.NOW, 560.0, 550.0, [])
        doc = sev.load(self.path)
        self.assertEqual([x['closed'] for x in doc['days']], [True, False])

    def test_proposals_are_never_applied(self):
        pid = sev.update(self.path, lambda d: sev.add_proposal(d, '把 risk_cap 降到 1.5%', '连续 3 天亏损', 'lower risk'))
        before = sev.load(self.path)['current_params']
        p = sev.update(self.path, lambda d: sev.decide(d, pid, 'approved', note='ok'))
        doc = sev.load(self.path)
        self.assertEqual(p['status'], 'approved'); self.assertIsNotNone(p['decided_at'])
        self.assertEqual(doc['current_params'], before)
        with self.assertRaises(ValueError):
            sev.decide(doc, pid, 'applied')
        with self.assertRaises(ValueError):
            sev.add_proposal(doc, '', 'x')

    def test_cli_review_propose_show_seed(self):
        f = str(self.path)
        (Path(self.tmp.name) / 'state.json').write_text(json.dumps(dict(day='2026-12-15', day_start=696.3365, paused=True)))
        env = Path(self.tmp.name) / 'ai.env'
        env.write_text('DEEPSEEK_API_KEY=sk-secret-should-not-appear\nOKX_AI_GATE=1\nDEEPSEEK_MODEL=deepseek/deepseek-v4-flash\nOKX_AI_GATE_RISK=0.02\n')
        with mock.patch('sys.stdout'):
            self.assertEqual(sev.main(['--file', f, 'seed', '--env-file', str(env)]), 0)
            sev.main(['--file', f, 'propose', '--change', 'max_new 3→2', '--rationale', '审批通过率低'])
            sev.main(['--file', f, 'review', '--summary', '今日无开仓，参数不变'])
            sev.main(['--file', f, 'show'])
        doc = sev.load(self.path)
        self.assertEqual(doc['days'][0]['date'], '2026-12-15'); self.assertEqual(doc['days'][0]['day_start'], 696.3365)
        self.assertEqual(doc['current_params']['model'], 'deepseek/deepseek-v4-flash'); self.assertTrue(doc['current_params']['paused'])
        self.assertEqual(doc['proposals'][0]['status'], 'pending'); self.assertEqual(doc['proposals'][0]['by'], 'grok')
        self.assertEqual(doc['last_reviewed']['summary'], '今日无开仓，参数不变')
        self.assertNotIn('sk-secret', self.path.read_text())
        self.assertEqual(oct(self.path.stat().st_mode & 0o777), '0o600')

    def test_change_note_and_refresh_keep_history(self):
        old_day = dict(date='2026-12-15', day_start=696.3365, end_equity=None, daily_stop=dict(fired=False, at=None, equity=None, day_start=None),
                       note_20pct_era=True, trades=[], runs=0)
        doc = sev.new_doc(t.NOW); doc['days'] = [json.loads(json.dumps(old_day))]
        doc['current_params'] = dict(daily_stop=.20)
        sev.save(self.path, doc)
        before = json.dumps(sev.load(self.path)['days'], sort_keys=True)
        with mock.patch('sys.stdout'):
            sev.main(['--file', str(self.path), 'note', '--date', '2026-12-15', '--summary', '日亏硬停由 20% 改回 25%（用户要求）',
                      '--param', 'daily_stop', '--old', '0.20', '--new', '0.25'])
        sev.update(self.path, lambda d: sev.refresh_params(d, sev.live_params(ai.gate_settings({}), paused=True)))
        doc = sev.load(self.path)
        self.assertEqual(json.dumps(doc['days'], sort_keys=True), before)
        self.assertEqual(doc['current_params']['daily_stop'], .25)
        self.assertIn('0.75', doc['current_params']['daily_stop_rule'])
        self.assertEqual((doc['changes'][0]['old'], doc['changes'][0]['new'], doc['changes'][0]['by']), ('0.20', '0.25', 'user'))

    def test_daily_stop_records_its_limit(self):
        sev.record_run(self.path, '2026-12-17', t.NOW, 500.0, 700.0, [dict(action='daily_halt', ts='z', equity=500.0, day_start=700.0)],
                       params=sev.live_params(None))
        self.assertEqual(sev.load(self.path)['days'][0]['daily_stop']['limit'], .25)

    def test_corrupt_file_is_not_overwritten(self):
        self.path.write_text('{broken')
        with self.assertRaises(ValueError):
            sev.update(self.path, lambda d: sev.set_review(d, 'x'))
        self.assertEqual(self.path.read_text(), '{broken')


if __name__ == '__main__':
    unittest.main()
