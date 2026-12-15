"""UG-111 (2026-12-15): BTC trend entry filter + 2 % trader loss cap in okx_demo_trader.open().
UG-115 (2026-12-15) changed production to BTC_TREND_MODE 'halve', a 4 % cap and the UG-115 entry rules; this suite keeps
testing the UG-111 behaviour (still selectable for a rollback: BTC_TREND_MODE 'block', cap 2 %, UG115_RULES False), see
setUpModule. The UG-115 production values are tested in test_ug115_high_yield.py."""
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import okx_demo_trader as odt  # noqa: E402
from test_okx_demo_trader import FakeOKX, NOW_MS, paper, long_btc, run  # noqa: E402

H = 3600_000
LAST_CLOSED = (NOW_MS // H - 1) * H          # newest confirmed 1H bar (open time) at NOW


def candles(closes, last=LAST_CLOSED, open_bar=True):
    """OKX /market/candles rows, newest first: closes oldest to newest, the last one at open time 'last'; plus an
    unconfirmed current bar (confirm '0') whose close must be ignored."""
    n = len(closes)
    rows = [[str(last - (n - 1 - i) * H), str(c), str(c), str(c), str(c), '1', '1', '1', '1'] for i, c in enumerate(closes)]
    if open_bar:
        rows.append([str(last + H), '1', '1', '1', '999999', '1', '1', '1', '0'])
    return list(reversed(rows))


_patchers = []


def setUpModule():
    for p in (mock.patch.object(odt, 'BTC_TREND_MODE', 'block'), mock.patch.object(odt, 'TRADER_MAX_LOSS_FRAC', .02),
              mock.patch.object(odt, 'UG115_RULES', False)):
        p.start(); _patchers.append(p)


def tearDownModule():
    while _patchers:
        _patchers.pop().stop()


UP = [100.0 + i for i in range(168)]          # last close above its 168-bar SMA
DOWN = [300.0 - i for i in range(168)]


def utc_now():
    return odt.datetime.fromtimestamp(NOW_MS / 1000, odt.timezone.utc)


class TrendFromCandlesTests(unittest.TestCase):
    def test_sign_of_last_close_against_the_168_bar_sma(self):
        self.assertEqual(odt.btc_trend_from_candles(candles(UP), NOW_MS), 1)
        self.assertEqual(odt.btc_trend_from_candles(candles(DOWN), NOW_MS), -1)
        self.assertEqual(odt.btc_trend_from_candles(candles([50.0] * 168), NOW_MS), 0)

    def test_unconfirmed_bar_is_ignored(self):
        # the open bar's huge close would flip a downtrend to up if it were counted
        self.assertEqual(odt.btc_trend_from_candles(candles(DOWN, open_bar=True), NOW_MS), -1)

    def test_unknown_when_too_few_bars_a_gap_or_stale(self):
        self.assertIsNone(odt.btc_trend_from_candles(candles(UP[:167]), NOW_MS))
        rows = candles(UP); del rows[50]                                  # one missing hour inside the window
        self.assertIsNone(odt.btc_trend_from_candles(rows, NOW_MS))
        self.assertIsNone(odt.btc_trend_from_candles(candles(UP, last=LAST_CLOSED - 4 * H), NOW_MS))
        self.assertIsNone(odt.btc_trend_from_candles([], NOW_MS))
        self.assertIsNone(odt.btc_trend_from_candles([['x']], NOW_MS))

    def test_only_the_newest_168_bars_count(self):
        closes = [1000.0] * 50 + UP                                    # older high closes outside the window do not matter
        self.assertEqual(odt.btc_trend_from_candles(candles(closes), NOW_MS), 1)


class LossCapTests(unittest.TestCase):
    def test_reduces_to_two_percent_never_increases(self):
        # equity 1000, px 100, 5 % stop: 2 % cap = 20 USDT / 5 USDT per unit = 4 units
        self.assertEqual(odt.trader_loss_cap_contracts(Decimal('10'), 1000, 100.0, .05, 1.0, '0.01', frac=.02), (Decimal('4.00'), True))
        self.assertEqual(odt.trader_loss_cap_contracts(Decimal('3'), 1000, 100.0, .05, 1.0, '0.01', frac=.02), (Decimal('3'), False))

    def test_no_equity_means_zero(self):
        self.assertEqual(odt.trader_loss_cap_contracts(Decimal('3'), 0, 100.0, .05, 1.0, '0.01')[0], 0)
        self.assertEqual(odt.trader_loss_cap_contracts(Decimal('3'), -5, 100.0, .05, 1.0, '0.01')[0], 0)

    def test_ug111_mode_values(self):     # the UG-111 rollback mode (setUpModule); production values: test_ug115_high_yield
        self.assertEqual(odt.TRADER_MAX_LOSS_FRAC, .02)
        self.assertEqual(odt.BTC_TREND_MODE, 'block')
        self.assertTrue(odt.BTC_TREND_FILTER)
        self.assertEqual(odt.BTC_TREND_BARS, 168)
        self.assertEqual(odt.HARD_DAILY_STOP, .25)


def short_btc(**kw):
    return dict(long_btc(), side=-1, stop=71400.0, **kw)


class MirrorFilterTests(unittest.TestCase):
    def fake(self, closes):
        f = FakeOKX()
        if closes is not None:
            f.candles = {'BTC-USDT-SWAP': candles(closes)}
        return f

    def orders(self, fake):
        return [b for p, b in fake.posts if p == '/api/v5/trade/order']

    def test_long_opens_with_btc_uptrend_and_is_skipped_against_a_downtrend(self):
        f = self.fake(UP); m, _ = run(f, paper(**{'BTC-USDT-SWAP': long_btc()}))
        self.assertEqual(len(self.orders(f)), 1)
        f = self.fake(DOWN); m, _ = run(f, paper(**{'BTC-USDT-SWAP': long_btc()}))
        self.assertEqual(f.posts, [])
        self.assertTrue(any(a.get('reason') == 'against_btc_trend' and a.get('btc_trend') == -1 for a in m.actions))

    def test_short_is_the_mirror_image(self):
        f = self.fake(DOWN); run(f, paper(**{'BTC-USDT-SWAP': short_btc()}))
        self.assertEqual(len(self.orders(f)), 1)
        f = self.fake(UP); m, _ = run(f, paper(**{'BTC-USDT-SWAP': short_btc()}))
        self.assertEqual(f.posts, [])

    def test_no_candles_fails_closed_and_candles_are_fetched_once_per_run(self):
        f = self.fake(None); m, _ = run(f, paper(**{'BTC-USDT-SWAP': long_btc()}))
        self.assertEqual(f.posts, [])
        self.assertTrue(any(a.get('reason') == 'btc_trend_unavailable' for a in m.actions))
        f = self.fake(UP)
        sig = {'BTC-USDT-SWAP': long_btc(), 'XRP-USDT-SWAP': dict(long_btc(), entry=1.25, stop=1.2)}
        run(f, paper(**sig))
        self.assertEqual(f.candle_calls, 1)

    def test_against_trend_signal_never_reaches_the_ai_gate(self):
        gate = mock.Mock(); gate.review.return_value = True; gate.sizing = None; gate.last = {}
        f = self.fake(DOWN)
        m = odt.Mirror(f, dict(odt.new_state(), paused=False), paper(**{'BTC-USDT-SWAP': long_btc()}), utc_now(), False)
        m.ai_gate = gate
        m.run('run')
        gate.review.assert_not_called()


class MirrorLossCapTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, odt, 'MAJOR_FACTOR', odt.MAJOR_FACTOR); odt.MAJOR_FACTOR = 1.0
        odt.configure_evolved()
        self.addCleanup(lambda: (setattr(odt, 'ACTIVE_PROFILE', None), odt.configure_volume_test(odt.datetime(2026, 1, 1, tzinfo=odt.timezone.utc))))

    def opened(self, fake, sig, gate=None):
        fake.candles = {'BTC-USDT-SWAP': candles(UP)}
        m = odt.Mirror(fake, dict(odt.new_state(), paused=False), paper(**sig), utc_now(), False)
        if gate is not None:
            m.ai_gate = gate
        m.run('run')
        return m, [a for a in m.actions if a['action'] == 'open']

    def test_strategy_risk_gene_of_eight_percent_is_capped_at_two_percent_of_equity(self):
        m, opened = self.opened(FakeOKX(), {'BTC-USDT-SWAP': dict(long_btc(), strategy='evolved', risk=.08)})
        self.assertEqual(len(opened), 1)
        self.assertLessEqual(opened[0]['risk_usdt'], .02 * m.equity + 1e-6)
        self.assertGreater(opened[0]['risk_usdt'], .019 * m.equity)
        self.assertEqual(opened[0]['loss_capped'], .02)

    def test_cap_holds_even_when_the_ai_gate_would_allow_more(self):
        gate = mock.Mock(); gate.review.return_value = True; gate.sizing = None; gate.last = {}
        gate.cap_contracts.side_effect = lambda contracts, *a, **k: contracts     # a gate that lets 8 % through
        m, opened = self.opened(FakeOKX(), {'BTC-USDT-SWAP': dict(long_btc(), strategy='evolved', risk=.08)}, gate)
        self.assertEqual(len(opened), 1)
        self.assertLessEqual(opened[0]['risk_usdt'], .02 * m.equity + 1e-6)

    def test_three_capped_losses_stay_under_eight_percent(self):
        m, opened = self.opened(FakeOKX(), {'BTC-USDT-SWAP': dict(long_btc(), strategy='evolved', risk=.10)})
        self.assertLess(3 * opened[0]['risk_usdt'], .08 * m.equity)

    def test_hard_daily_stop_still_blocks_after_the_filter_and_cap(self):
        fake = FakeOKX(equity=700)
        fake.candles = {'BTC-USDT-SWAP': candles(UP)}
        state = dict(odt.new_state(), paused=False, day=odt.local_day(utc_now()), day_start=1000.0)
        m = odt.Mirror(fake, state, paper(**{'BTC-USDT-SWAP': dict(long_btc(), strategy='evolved')}), utc_now(), False)
        m.run('run')
        self.assertEqual([p for p, _ in fake.posts if p == '/api/v5/trade/order'], [])


if __name__ == '__main__':
    unittest.main()
