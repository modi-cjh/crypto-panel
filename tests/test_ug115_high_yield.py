"""UG-115 (2026-12-15, user-approved 「高收益改造方案」): BTC trend halves instead of blocking, 4 % trader loss cap, explicit
2 % target risk, 4H RSI(14) + breakout entry condition, swing stop instead of the ATR stop, AI gate risk cap 4 %."""
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import okx_demo_trader as odt  # noqa: E402
import ai_supervisor as ais  # noqa: E402
from test_okx_demo_trader import FakeOKX, NOW, NOW_MS, paper, long_btc  # noqa: E402
from test_ug111_entry_filter import candles as candles_1h, UP, DOWN  # noqa: E402

H4 = 4 * 3600_000
LAST4 = (NOW_MS // H4 - 1) * H4               # newest closed 4H bar (open time) at NOW


def bars4(ohlc, last=LAST4, open_bar=True):
    """OKX 4H rows newest first from [(o, h, l, c)] oldest → newest, plus an unconfirmed current bar."""
    n = len(ohlc)
    rows = [[str(last - (n - 1 - i) * H4), str(o), str(h), str(l), str(c), '1', '1', '1', '1'] for i, (o, h, l, c) in enumerate(ohlc)]
    if open_bar:
        rows.append([str(last + H4), '1', '999999', '0.0001', '1', '1', '1', '1', '0'])
    return list(reversed(rows))


def long_setup(x=69700.0, step=100.0, half=50.0, n=60, jump=400.0):
    """n−1 falling bars (close −step each, high/low ±half) ending at close x, then a bar closing at x + jump: RSI ≈ 24
    (< 30) and, with jump > 3.5 × step, the close is above the highest high of the 3 bars before it (x + 3 step + half)."""
    closes = [x + step * (n - 2 - i) for i in range(n - 1)]
    out, prev = [], closes[0] + step
    for c in closes:
        out.append((prev, max(prev, c) + half, min(prev, c) - half, c)); prev = c
    out.append((x, x + jump + 10, x - half, x + jump))
    return out


def short_setup(x=70300.0, step=100.0, half=50.0, n=60, jump=400.0):
    closes = [x - step * (n - 2 - i) for i in range(n - 1)]
    out, prev = [], closes[0] - step
    for c in closes:
        out.append((prev, max(prev, c) + half, min(prev, c) - half, c)); prev = c
    out.append((x, x + half, x - jump - 10, x - jump))
    return out


class Fake4H(FakeOKX):
    """FakeOKX serving 4H candles (self.c4h, per coin) apart from the 1H ones (self.candles: BTC trend, trailing)."""
    def __init__(self, *a, c4h=None, **k):
        super().__init__(*a, **k)
        self.c4h, self.calls4h = c4h or {}, 0

    def request(self, method, path, body=None):
        if method == 'GET' and path.startswith('/api/v5/market/candles') and 'bar=4H' in path:
            self.calls4h += 1
            inst = path.split('instId=')[1].split('&')[0]
            return {'code': '0', 'data': list(self.c4h.get(inst, []))}
        return super().request(method, path, body)


class RsiTests(unittest.TestCase):
    def test_simple_cases(self):
        self.assertEqual(odt.rsi_wilder([float(i) for i in range(30)]), 100.0)
        self.assertEqual(odt.rsi_wilder([float(30 - i) for i in range(30)]), 0.0)
        self.assertEqual(odt.rsi_wilder([5.0] * 30), 50.0)
        self.assertIsNone(odt.rsi_wilder([1.0] * 14))

    def test_wilder_smoothing_by_hand(self):
        # 14 changes of −1 (seed loss 1, gain 0), then +2.6: gain 2.6/14, loss 13/14 → RSI = 100 − 100/(1 + 2.6/13)
        closes = [100.0 - i for i in range(15)] + [86.0 + 2.6]
        self.assertAlmostEqual(odt.rsi_wilder(closes), 100 - 100 / (1 + 2.6 / 13), places=9)

    def test_production_parameters(self):
        self.assertEqual((odt.RSI_PERIOD, odt.RSI_LONG_MAX, odt.RSI_SHORT_MIN, odt.RESIST_LOOKBACK), (14, 30, 70, 3))
        self.assertEqual((odt.SWING_LOOKBACK, odt.SWING_BUFFER, odt.ENTRY_BAR), (12, .002, '4H'))


class ClosedBarsTests(unittest.TestCase):
    def test_unconfirmed_and_not_yet_closed_bars_are_ignored(self):
        b = odt.closed_bars(bars4(long_setup()), NOW_MS)
        self.assertEqual(len(b), odt.ENTRY_MIN_BARS)
        self.assertEqual(b[-1][0], LAST4)

    def test_fails_closed_when_short_gapped_or_stale(self):
        self.assertIsNone(odt.closed_bars(bars4(long_setup()[-30:]), NOW_MS))
        rows = bars4(long_setup()); del rows[20]
        self.assertIsNone(odt.closed_bars(rows, NOW_MS))
        self.assertIsNone(odt.closed_bars(bars4(long_setup(), last=LAST4 - 2 * H4), NOW_MS))
        self.assertIsNone(odt.closed_bars([], NOW_MS))
        self.assertIsNone(odt.closed_bars([['x']], NOW_MS))


class EntryConditionTests(unittest.TestCase):
    def test_long_needs_oversold_rsi_and_a_close_above_the_previous_three_highs(self):
        okay, info = odt.ug115_entry(bars4(long_setup()), 1, NOW_MS, 70000.0)
        self.assertTrue(okay, info)
        self.assertLess(info['rsi'], 30)
        self.assertEqual(info['level'], 69700.0 + 350)          # highest high of the 3 bars before the last
        self.assertEqual(info['swing'], 69650.0)                 # lowest low of the last 12 closed bars
        self.assertAlmostEqual(info['stop'], 69650.0 * 0.998)

    def test_long_without_breakout_or_without_oversold_is_no_entry(self):
        okay, info = odt.ug115_entry(bars4(long_setup(jump=200.0)), 1, NOW_MS, 70000.0)   # 69900 < 70050
        self.assertEqual((okay, info['reason']), (False, 'entry_breakout_not_met'))
        rising = [(100.0 + i, 101.5 + i, 99.5 + i, 101.0 + i) for i in range(60)]          # RSI 100: not oversold
        okay, info = odt.ug115_entry(bars4(rising), 1, NOW_MS, 161.0)
        self.assertEqual((okay, info['reason']), (False, 'entry_rsi_not_met'))

    def test_short_is_the_mirror_image(self):
        okay, info = odt.ug115_entry(bars4(short_setup()), -1, NOW_MS, 70000.0)
        self.assertTrue(okay, info)
        self.assertGreater(info['rsi'], 70)
        self.assertEqual(info['level'], 70300.0 - 350)
        self.assertEqual(info['swing'], 70350.0)
        self.assertAlmostEqual(info['stop'], 70350.0 * 1.002)
        okay, info = odt.ug115_entry(bars4(long_setup()), -1, NOW_MS, 70000.0)              # oversold: no short
        self.assertFalse(okay)

    def test_swing_stop_on_the_wrong_side_or_missing_candles_is_no_entry(self):
        okay, info = odt.ug115_entry(bars4(long_setup()), 1, NOW_MS, 69000.0)              # price below the swing stop
        self.assertEqual((okay, info['reason']), (False, 'swing_stop_wrong_side'))
        okay, info = odt.ug115_entry([], 1, NOW_MS, 70000.0)
        self.assertEqual((okay, info['reason']), (False, 'entry_4h_unavailable'))


class ProductionValueTests(unittest.TestCase):
    def test_values(self):
        self.assertTrue(odt.UG115_RULES)
        self.assertEqual(odt.TRADER_MAX_LOSS_FRAC, .04)
        self.assertEqual(odt.TARGET_RISK_FRAC, .02)
        self.assertTrue(odt.BTC_TREND_FILTER)
        self.assertEqual((odt.BTC_TREND_MODE, odt.COUNTER_TREND_RISK_FACTOR, odt.BTC_TREND_BARS), ('halve', .5, 168))
        self.assertEqual(odt.HARD_DAILY_STOP, .25)                         # unchanged

    def test_trader_cap_is_four_percent(self):
        # equity 1000, px 100, 5 % stop: 4 % = 40 USDT / 5 per unit = 8 units
        self.assertEqual(odt.trader_loss_cap_contracts(Decimal('10'), 1000, 100.0, .05, 1.0, '0.01'), (Decimal('8.00'), True))
        self.assertEqual(odt.trader_loss_cap_contracts(Decimal('7'), 1000, 100.0, .05, 1.0, '0.01'), (Decimal('7'), False))

    def test_ai_gate_cap_is_four_percent_in_code_and_env(self):
        self.assertEqual(ais.GATE_DEFAULTS['risk'][0], .04)
        self.assertEqual(ais.gate_settings({})['risk'], .04)
        self.assertEqual(ais.gate_settings({'OKX_AI_GATE_RISK': '0.04'})['risk'], .04)
        self.assertEqual(ais.gate_settings({'OKX_AI_GATE_RISK': '0.2'})['risk'], .05)   # still clamped at 5 %


class MirrorTests(unittest.TestCase):
    def setUp(self):
        odt.configure_evolved()
        self.addCleanup(lambda: (setattr(odt, 'ACTIVE_PROFILE', None), odt.configure_volume_test(odt.datetime(2026, 1, 1, tzinfo=odt.timezone.utc))))

    def sig(self, **kw):
        return {'BTC-USDT-SWAP': dict(long_btc(), strategy='evolved', risk=.08, sizing='margin', **kw)}

    def fake(self, trend=UP, c4h='long', **k):
        f = Fake4H(c4h={'BTC-USDT-SWAP': bars4(long_setup() if c4h == 'long' else short_setup())} if c4h else {}, **k)
        f.candles = {'BTC-USDT-SWAP': candles_1h(trend)} if trend is not None else {}
        return f

    def go(self, fake, sig, gate=None, state=None, now=NOW):
        state = state if state is not None else dict(odt.new_state(), paused=False)
        m = odt.Mirror(fake, state, paper(**sig), now, False)
        if gate is not None:
            m.ai_gate = gate
        m.run('run')
        return m, state

    def opens(self, m):
        return [a for a in m.actions if a['action'] == 'open']

    def orders(self, fake):
        return [b for p, b in fake.posts if p == '/api/v5/trade/order']

    def test_with_trend_entry_risks_two_percent_at_the_swing_stop(self):
        f = self.fake()
        m, state = self.go(f, self.sig())
        o = self.opens(m)
        self.assertEqual(len(o), 1, m.actions)
        stop = 69650.0 * 0.998
        self.assertEqual(self.orders(f)[0]['attachAlgoOrds'][0]['slTriggerPx'], odt.fmt(odt.quantize(stop, Decimal('0.1'), odt.ROUND_HALF_UP)))
        self.assertLessEqual(o[0]['risk_usdt'], .02 * m.equity + 1e-6)     # strategy gene 8 % / margin sizing replaced by 2 %
        self.assertGreater(o[0]['risk_usdt'], .0195 * m.equity)
        self.assertEqual(o[0]['stop_rule'], 'swing')
        mir = next(iter(state['mirrored'].values()))
        self.assertEqual(mir['stop_rule'], 'swing')
        self.assertAlmostEqual(mir['init_stop'], stop)
        self.assertAlmostEqual(mir['dist'], 70000.0 - stop)
        self.assertNotIn('trend_risk_factor', o[0])

    def test_counter_trend_or_unknown_trend_is_halved_not_blocked(self):
        for trend in (DOWN, None):
            f = self.fake(trend=trend)
            m, _ = self.go(f, self.sig())
            o = self.opens(m)
            self.assertEqual(len(o), 1, m.actions)
            self.assertLessEqual(o[0]['risk_usdt'], .01 * m.equity + 1e-6)
            self.assertGreater(o[0]['risk_usdt'], .0095 * m.equity)
            self.assertEqual(o[0]['trend_risk_factor'], .5)

    def test_block_mode_still_available_for_rollback(self):
        with mock.patch.object(odt, 'BTC_TREND_MODE', 'block'):
            f = self.fake(trend=DOWN)
            m, _ = self.go(f, self.sig())
        self.assertEqual(self.orders(f), [])
        self.assertTrue(any(a.get('reason') == 'against_btc_trend' for a in m.actions))

    def test_condition_not_met_or_no_4h_candles_opens_nothing_and_never_asks_the_gate(self):
        gate = mock.Mock(); gate.review.return_value = True; gate.sizing = None; gate.last = {}
        for c4h, reason in (('short', 'entry_rsi_not_met'), (None, 'entry_4h_unavailable')):
            f = self.fake(c4h=c4h)
            m, _ = self.go(f, self.sig(), gate=gate)
            self.assertEqual(f.posts, [])
            self.assertTrue(any(a.get('reason') == reason for a in m.actions), m.actions)
        gate.review.assert_not_called()

    def test_4h_candles_are_fetched_once_per_coin_per_run(self):
        f = self.fake()
        m = odt.Mirror(f, dict(odt.new_state(), paused=False), paper(**self.sig()), NOW, False)
        m.entry_candles('BTC-USDT-SWAP'); m.entry_candles('BTC-USDT-SWAP')
        self.assertEqual(f.calls4h, 1)

    def test_gate_and_trader_caps_still_apply(self):
        gate = mock.Mock(); gate.review.return_value = True; gate.sizing = None; gate.last = {}
        gate.cap_contracts.side_effect = lambda contracts, *a, **k: contracts / 2   # a gate that halves
        m, _ = self.go(self.fake(), self.sig(), gate=gate)
        self.assertLessEqual(self.opens(m)[0]['risk_usdt'], .01 * m.equity + 1e-6)
        with mock.patch.object(odt, 'TARGET_RISK_FRAC', .08):                    # even a bigger target stays ≤ 4 %
            m, _ = self.go(self.fake(), self.sig())
        o = self.opens(m)[0]
        self.assertLessEqual(o['risk_usdt'], .04 * m.equity + 1e-6)
        self.assertEqual(o['loss_capped'], .04)

    def test_short_entry_mirror_image(self):
        f = self.fake(trend=DOWN, c4h='short')
        sig = {'BTC-USDT-SWAP': dict(long_btc(), side=-1, stop=71400.0, strategy='evolved', risk=.08)}
        m, _ = self.go(f, sig)
        o = self.opens(m)
        self.assertEqual(len(o), 1, m.actions)
        self.assertEqual(float(self.orders(f)[0]['attachAlgoOrds'][0]['slTriggerPx']), round(70350.0 * 1.002, 1))

    def test_hard_daily_stop_still_blocks(self):
        f = self.fake(equity=700)
        state = dict(odt.new_state(), paused=False, day=odt.local_day(NOW), day_start=1000.0)
        self.go(f, self.sig(), state=state)
        self.assertEqual(self.orders(f), [])

    def test_later_runs_keep_the_swing_stop_and_target_not_the_paper_atr_ones(self):
        f = self.fake()
        m, state = self.go(f, self.sig())
        mir = next(iter(state['mirrored'].values()))
        held = [dict(instId='BTC-USDT-SWAP', posSide='long', pos=mir['contracts'], avgPx='70000', mgnMode='cross')]
        sl = odt.fmt(odt.quantize(mir['stop'], Decimal('0.1'), odt.ROUND_HALF_UP))
        tp = odt.fmt(odt.quantize(mir['target'], Decimal('0.1'), odt.ROUND_HALF_UP))
        later = self.fake(positions=held, algos=[dict(instId='BTC-USDT-SWAP', posSide='long', algoId='a1', slTriggerPx=sl, tpTriggerPx=tp)])
        # the paper's ATR stop (69 900) is tighter than the swing stop and its target differs: neither is applied
        self.go(later, self.sig(stop=69900.0, tp=71000.0, dist=100.0), state=state, now=NOW + odt.timedelta(hours=1))
        self.assertEqual(later.posts, [])
        self.assertAlmostEqual(state['mirrored'][next(iter(state['mirrored']))]['stop'], mir['stop'])

    def test_missing_exchange_stop_is_restored_at_the_swing_stop(self):
        f = self.fake()
        m, state = self.go(f, self.sig())
        mir = next(iter(state['mirrored'].values()))
        held = [dict(instId='BTC-USDT-SWAP', posSide='long', pos=mir['contracts'], avgPx='70000', mgnMode='cross')]
        later = self.fake(positions=held)
        self.go(later, self.sig(stop=69900.0), state=state, now=NOW + odt.timedelta(hours=1))
        algo = next(b for q, b in later.posts if q == '/api/v5/trade/order-algo' and 'slTriggerPx' in b)
        self.assertEqual(algo['slTriggerPx'], odt.fmt(odt.quantize(mir['stop'], Decimal('0.1'), odt.ROUND_HALF_UP)))


if __name__ == '__main__':
    unittest.main()
