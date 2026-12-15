"""UG-111 (2026-12-15): the BTC trend filter (okx_demo_trader.BTC_TREND_FILTER) fetches BTC 1H candles before every new
entry, which the older fakes in these suites do not serve. Suites written before it import setUpModule / tearDownModule
from here so their entry tests run with the filter off; the filter itself is tested in test_ug111_entry_filter.py.
These suites assert the strategy / margin / DeepSeek sizing formulas themselves, so they also run without the 2 %
trader loss cap (TRADER_MAX_LOSS_FRAC); the cap on top of those formulas is tested in test_ug111_entry_filter.py.
UG-115 (2026-12-15): the same suites also run without the UG-115 high-yield rules (okx_demo_trader.UG115_RULES: 4H RSI +
breakout entry condition, swing stop, explicit 2 % target risk) and with the AI gate's pre-UG-115 2 % default risk cap,
because they assert the older entry / sizing formulas; UG-115 itself is tested in test_ug115_high_yield.py."""
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import okx_demo_trader as odt  # noqa: E402
import ai_supervisor as ais  # noqa: E402

_patchers = []


def start(legacy_loss_cap=False):
    ps = [mock.patch.object(odt, 'BTC_TREND_FILTER', False), mock.patch.object(odt, 'UG115_RULES', False),
          mock.patch.dict(ais.GATE_DEFAULTS, risk=(.02, .005, .05))]
    if legacy_loss_cap:
        ps.append(mock.patch.object(odt, 'TRADER_MAX_LOSS_FRAC', None))
    for p in ps:
        p.start()
        _patchers.append(p)


def stop():
    while _patchers:
        _patchers.pop().stop()


def setUpModule():
    start(legacy_loss_cap=True)


def tearDownModule():
    stop()
