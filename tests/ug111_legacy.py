"""UG-111 (2026-12-15): the BTC trend filter (okx_demo_trader.BTC_TREND_FILTER) fetches BTC 1H candles before every new
entry, which the older fakes in these suites do not serve. Suites written before it import setUpModule / tearDownModule
from here so their entry tests run with the filter off; the filter itself is tested in test_ug111_entry_filter.py.
These suites assert the strategy / margin / DeepSeek sizing formulas themselves, so they also run without the 2 %
trader loss cap (TRADER_MAX_LOSS_FRAC); the cap on top of those formulas is tested in test_ug111_entry_filter.py."""
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import okx_demo_trader as odt  # noqa: E402

_patchers = []


def start(legacy_loss_cap=False):
    ps = [mock.patch.object(odt, 'BTC_TREND_FILTER', False)]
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
