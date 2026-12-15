"""REAL-TIME WATCH (tools/rt_watch.py): fake clock + fake public price feed, temporary data / state directories.
No network: the feed is a dict the test changes between ticks."""
import json
import os
import re
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import live_sync  # noqa: E402
import rt_watch as rt  # noqa: E402

T0 = datetime(2026, 12, 15, 3, 20, tzinfo=timezone.utc).timestamp()      # H:20, outside the signal window
SUI, SOL, ETH, BTC = 'SUI-USDT-SWAP', 'SOL-USDT-SWAP', 'ETH-USDT-SWAP', 'BTC-USDT-SWAP'


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


class Feed:
    def __init__(self, prices):
        self.prices, self.fail, self.calls = dict(prices), False, 0

    def __call__(self, *args, **kw):
        assert not args and not kw, 'the watcher must call the public feed without arguments (no keys)'
        self.calls += 1
        if self.fail:
            raise OSError('down')
        return dict(self.prices)


def summary(at, equity=10000.0, day_start=10000.0, mirrors=None, positions=None, halted=False):
    if positions is None:
        positions = [dict(inst=SUI, side='net', contracts='100', avgPx='4', markPx='4', ctVal=1, ours=True),
                     dict(inst=ETH, side='net', contracts='1', avgPx='3000', markPx='3000', ctVal=1, ours=False)]
    if mirrors is None:
        mirrors = [dict(inst=SUI, side=1, posSide='net', stop=3.0, live_dist=2.0, entry=4.0, init_stop=2.0, status='open', key='a')]
    return dict(updated_at=datetime.fromtimestamp(at, timezone.utc).isoformat().replace('+00:00', 'Z'), equity=equity,
                day_start=day_start, halted=halted, positions=positions, open_mirrors=mirrors)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.data, self.state = Path(tmp.name) / 'data', Path(tmp.name) / 'rt'
        (self.data / 'okx_live').mkdir(parents=True)
        self.clock = Clock()
        self.feed = Feed({SUI: 4.0, ETH: 3000.0, BTC: 100000.0, SOL: 200.0})

    def put(self, **kw):
        """Write summary.json like the trader does (temporary file + rename → new inode)."""
        self.last_put = dict(kw)
        p = self.data / 'okx_live' / 'summary.json'
        tmp = p.with_name('.summary.tmp')
        tmp.write_text(json.dumps(summary(kw.pop('at', self.clock.t), **kw)))
        os.replace(tmp, p)
        self.put_at = self.clock.t

    def watcher(self, env=None):
        return rt.Watcher(self.data, self.state, fetch=self.feed, clock=self.clock, env=env or {})

    def step(self, w, secs, **prices):
        """Advance the clock; like the 15-minute trader, rewrite the summary when it would be older than 10 min."""
        self.clock.t += secs
        if getattr(self, 'put_at', None) is not None and self.clock.t - self.put_at > 600 and 'at' not in self.last_put:
            self.put(**self.last_put)
        self.feed.prices.update({k.replace('_', '-'): v for k, v in prices.items()})
        return w.tick()

    def events(self):
        p = self.state / rt.EVENTS
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


class ModeTests(unittest.TestCase):
    def test_default_and_invalid_are_shadow(self):
        self.assertEqual(rt.rt_mode({}), 'shadow')
        for v in ('', 'live', 'on', '1', 'triggers', 'shadow'):
            self.assertEqual(rt.rt_mode({'OKX_RT_MODE': v}), 'shadow', v)
        self.assertEqual(rt.rt_mode({'OKX_RT_MODE': 'trigger'}), 'trigger')
        self.assertEqual(rt.rt_mode({'OKX_RT_MODE': ' Trigger '}), 'trigger')

    def test_source_is_keyless_and_public_only(self):
        src = (Path(rt.__file__)).read_text()
        for bad in ('import okx_demo_trader', 'from okx_demo_trader', '/api/v5/account', '/api/v5/trade', 'OK-ACCESS',
                    'OKX_API_KEY', 'OKX_API_SECRET', 'environ.get(\'OKX_API', 'okx-live.env', 'x-simulated-trading', 'systemctl'):
            self.assertNotIn(bad, src)
        self.assertIn('/api/v5/market/tickers', src)


class TriggerTests(Base):
    def test_day_loss_counts_manual_position_but_gives_it_no_stop_logic(self):
        self.put(equity=10000.0)
        w = self.watcher(); w.tick()
        # manual ETH (ours=false, 1 contract × 1) falls 2300 → est. equity 7700 = 23 % day loss
        out = self.step(w, 3, ETH_USDT_SWAP=700.0)
        self.assertEqual([e['type'] for e in out], ['day_loss'])
        e = out[0]
        self.assertTrue(e['would_trigger']); self.assertEqual(e['target'], 'trader'); self.assertEqual(e['mode'], 'shadow')
        self.assertAlmostEqual(e['est_equity'], 7700.0); self.assertAlmostEqual(e['day_loss'], .23)
        self.assertFalse(any(x['inst'] == ETH for x in self.events() if 'inst' in x))
        self.assertEqual([m[1] for m in w.program_positions()], [SUI])

    def test_day_loss_below_threshold_and_halted_and_old_day(self):
        self.put(equity=10000.0)
        w = self.watcher(); w.tick()
        self.assertEqual(self.step(w, 3, ETH_USDT_SWAP=900.0), [])           # 21 %
        self.put(equity=10000.0, halted=True); self.step(w, 3)
        self.assertEqual(self.step(w, 3, ETH_USDT_SWAP=500.0), [])           # trader already halted
        # a summary from yesterday (UTC+7) has yesterday's day_start: not used
        self.clock.t = datetime(2026, 12, 15, 17, 5, tzinfo=timezone.utc).timestamp()
        self.put(at=self.clock.t - 600, equity=10000.0)
        self.assertEqual(self.step(w, 3, ETH_USDT_SWAP=100.0), [])

    def test_near_stop(self):
        self.put(mirrors=[dict(inst=SUI, side=1, posSide='net', stop=3.6, live_dist=0.4, entry=4.0, status='open')])
        self.feed.prices[SUI] = 3.70
        w = self.watcher(); w.tick()
        out = self.step(w, 3, SUI_USDT_SWAP=3.67)          # 0.07 above the stop ≤ 0.2 × 0.4
        self.assertEqual([e['type'] for e in out], ['near_stop'])
        self.assertAlmostEqual(out[0]['dist_r'], .175)
        self.assertEqual(out[0]['r'], 0.4)

    def test_near_stop_short_and_r_fallback(self):
        self.put(positions=[dict(inst=SUI, side='net', contracts='-100', markPx='4', ctVal=1, ours=True)],
                 mirrors=[dict(inst=SUI, side=-1, posSide='net', stop=4.4, entry=4.0, init_stop=4.4, status='open')])
        w = self.watcher(); self.feed.prices[SUI] = 4.30; w.tick()
        out = self.step(w, 3, SUI_USDT_SWAP=4.33)
        self.assertEqual([e['type'] for e in out], ['near_stop'])

    def test_adverse_half_r_in_5_min(self):
        self.put(mirrors=[dict(inst=SUI, side=1, posSide='net', stop=3.0, live_dist=0.1, entry=4.0, status='open')])
        w = self.watcher(); w.tick()
        outs = [self.step(w, 60, SUI_USDT_SWAP=p) for p in (3.985, 3.97, 3.955)]
        self.assertEqual(outs, [[], [], []])
        out = self.step(w, 60, SUI_USDT_SWAP=3.94)
        self.assertEqual([e['type'] for e in out], ['adverse_r'])
        self.assertAlmostEqual(out[0]['move_r'], .6)

    def test_adverse_outside_window_not_counted(self):
        self.put(mirrors=[dict(inst=SUI, side=1, posSide='net', stop=3.0, live_dist=0.1, entry=4.0, status='open')])
        w = self.watcher(); w.tick()
        self.step(w, 200, SUI_USDT_SWAP=3.98)
        self.assertEqual(self.step(w, 200, SUI_USDT_SWAP=3.94), [])    # 4.0 is 400 s old; 3.98 → 3.94 = 0.4 R

    def test_sharp_move_ordinary_and_major(self):
        self.put(positions=[dict(inst=SUI, side='net', contracts='1', markPx='4', ctVal=1, ours=True),
                            dict(inst=SOL, side='long', contracts='1', markPx='200', ctVal=1, ours=True)],
                 mirrors=[dict(inst=SUI, side=1, posSide='net', stop=1.0, live_dist=3.0, status='open'),
                          dict(inst=SOL, side=1, posSide='long', stop=100.0, live_dist=100.0, status='open')])
        w = self.watcher(); w.tick()
        out = self.step(w, 30, SUI_USDT_SWAP=3.964, SOL_USDT_SWAP=198.2)     # SUI −0.9 % (no), SOL −0.9 % (major ≥ 0.8 %)
        self.assertEqual([(e['type'], e['inst'], e['window_s']) for e in out], [('sharp_move', SOL, 60)])
        self.assertTrue(out[0]['major'])
        self.step(w, rt.MIN_GAP_S)
        out = self.step(w, 30, SUI_USDT_SWAP=3.90)                           # SUI −2.5 % within 1 min
        self.assertEqual([(e['type'], e['inst']) for e in out if e['would_trigger']], [('sharp_move', SUI)])

    def test_favourable_move_is_not_sharp(self):
        self.put(mirrors=[dict(inst=SUI, side=1, posSide='net', stop=1.0, live_dist=3.0, status='open')])
        w = self.watcher(); w.tick()
        self.assertEqual(self.step(w, 30, SUI_USDT_SWAP=4.4), [])

    def test_stop_missing(self):
        self.put(mirrors=[dict(inst=SUI, side=1, posSide='net', stop=None, live_dist=0.4, status='open')])
        w = self.watcher()
        out = w.tick()
        self.assertEqual([e['type'] for e in out], ['stop_missing'])

    def test_manual_position_without_mirror_never_gets_stop_logic(self):
        self.put(positions=[dict(inst=ETH, side='net', contracts='1', markPx='3000', ctVal=1, ours=False)], mirrors=[])
        w = self.watcher(); w.tick()
        self.assertEqual(self.step(w, 30, ETH_USDT_SWAP=2800.0), [])         # −6.7 % on a major: not ours
        self.assertEqual(w.program_positions(), [])

    def test_mirror_without_ours_position_is_ignored(self):
        self.put(positions=[dict(inst=SUI, side='net', contracts='1', markPx='4', ctVal=1, ours=False)],
                 mirrors=[dict(inst=SUI, side=1, posSide='net', stop=None, live_dist=0.4, status='open')])
        self.assertEqual(self.watcher().tick(), [])

    def test_btc_shock_targets_supervisor(self):
        self.put(mirrors=[], positions=[])
        w = self.watcher(); w.tick()
        self.step(w, 120, BTC_USDT_SWAP=100800.0)
        out = self.step(w, 120, BTC_USDT_SWAP=101600.0)                       # +1.6 % in 4 min
        self.assertEqual([(e['type'], e['target']) for e in out], [('btc_shock', 'supervisor')])
        self.assertAlmostEqual(out[0]['move_pct'], 1.6)
        # the supervisor has its own budget: a trader trigger right after is not blocked by it
        self.put(mirrors=[dict(inst=SUI, side=1, posSide='net', stop=None, status='open')])
        out = self.step(w, 3)
        self.assertEqual([(e['type'], e['would_trigger']) for e in out if e['target'] == 'trader'], [('stop_missing', True)])
        self.assertEqual([(e['type'], e['suppressed']) for e in out if e['target'] == 'supervisor'], [('btc_shock', 'cooldown')])


class LimitTests(Base):
    def test_cooldown_and_repeat_logging(self):
        self.put(mirrors=[dict(inst=SUI, side=1, posSide='net', stop=None, status='open')])
        w = self.watcher()
        self.assertTrue(w.tick()[0]['would_trigger'])
        out = self.step(w, 3)
        self.assertEqual([(e['would_trigger'], e['suppressed']) for e in out], [(False, 'cooldown')])
        for _ in range(20):
            self.assertEqual(self.step(w, 3), [])                            # same key + reason: once per 5 min
        out = self.step(w, rt.REPEAT_LOG_S)
        self.assertEqual([e['suppressed'] for e in out], ['cooldown'])
        out = self.step(w, rt.KEY_COOLDOWN_S - rt.REPEAT_LOG_S)              # 30 min after the first start
        self.assertEqual([(e['would_trigger'], e['suppressed']) for e in out], [(True, None)])

    def test_min_gap_hourly_and_daily_caps(self):
        w = self.watcher()
        now = T0
        w.fired['trader'] = [now - 100]
        self.assertEqual(w.limit_reason('trader', now), 'min_gap')
        w.fired['trader'] = [now - 3000, now - 2000, now - 1000, now - 400]
        self.assertEqual(w.limit_reason('trader', now), 'hourly_cap')
        w.fired['trader'] = [now - 3700, now - 2000, now - 1000, now - 400]
        self.assertIsNone(w.limit_reason('trader', now))
        day0 = datetime(2026, 12, 15, tzinfo=timezone.utc).timestamp()
        w.fired['trader'] = [day0 + 60 + i * 300 for i in range(30)]          # 30 today, all > 1 h ago
        self.assertEqual(w.limit_reason('trader', T0 + 3 * 3600), 'daily_cap')
        self.assertIsNone(w.limit_reason('trader', day0 + 86400 + 60))         # new UTC day
        self.assertIsNone(w.limit_reason('supervisor', now))

    def test_min_gap_suppression_is_logged_and_retried(self):
        self.put(mirrors=[dict(inst=SUI, side=1, posSide='net', stop=None, status='open')])
        w = self.watcher(); w.tick()                                          # SUI stop_missing starts a run
        self.put(positions=[dict(inst=SUI, side='net', contracts='1', markPx='4', ctVal=1, ours=True),
                            dict(inst=SOL, side='net', contracts='1', markPx='200', ctVal=1, ours=True)],
                 mirrors=[dict(inst=SUI, side=1, posSide='net', stop=None, status='open'),
                          dict(inst=SOL, side=1, posSide='net', stop=None, status='open')])
        out = self.step(w, 60)
        sol = [e for e in out if e['inst'] == SOL]
        self.assertEqual([(e['would_trigger'], e['suppressed']) for e in sol], [(False, 'min_gap')])
        out = self.step(w, rt.MIN_GAP_S)
        self.assertEqual([(e['inst'], e['would_trigger']) for e in out if e['would_trigger']], [(SOL, True)])

    def test_events_in_one_poll_share_one_start(self):
        self.put(positions=[dict(inst=SUI, side='net', contracts='1', markPx='4', ctVal=1, ours=True),
                            dict(inst=SOL, side='net', contracts='1', markPx='200', ctVal=1, ours=True)],
                 mirrors=[dict(inst=SUI, side=1, posSide='net', stop=None, status='open'),
                          dict(inst=SOL, side=1, posSide='net', stop=None, status='open')])
        w = self.watcher()
        out = w.tick()
        self.assertEqual([e['would_trigger'] for e in out], [True, True])
        self.assertEqual(len(w.fired['trader']), 1)

    def test_hourly_cap_in_practice(self):
        insts = [f'C{i}-USDT-SWAP' for i in range(6)]
        self.feed.prices.update({i: 1.0 for i in insts})
        w = self.watcher()
        fired = []
        for n, inst in enumerate(insts):
            self.put(positions=[dict(inst=inst, side='net', contracts='1', markPx='1', ctVal=1, ours=True)],
                     mirrors=[dict(inst=inst, side=1, posSide='net', stop=None, status='open')])
            out = w.tick() if n == 0 else self.step(w, rt.MIN_GAP_S + 1)
            fired += [(e['inst'], e['suppressed']) for e in out]
        self.assertEqual([r for _, r in fired], [None, None, None, None, 'hourly_cap', 'hourly_cap'])

    def test_signal_window_only_day_loss(self):
        self.clock.t = datetime(2026, 12, 15, 4, 5, tzinfo=timezone.utc).timestamp()     # H:05
        self.put(mirrors=[dict(inst=SUI, side=1, posSide='net', stop=None, status='open')])
        w = self.watcher(); out = w.tick()
        self.assertEqual([(e['type'], e['suppressed'], e['signal_window']) for e in out], [('stop_missing', 'signal_window', True)])
        out = self.step(w, 3, ETH_USDT_SWAP=500.0)                            # day loss 25 %: still counts
        self.assertEqual([(e['type'], e['would_trigger']) for e in out], [('day_loss', True)])
        self.assertTrue(rt.in_signal_window(datetime(2026, 12, 15, 4, 1, 30, tzinfo=timezone.utc).timestamp()))
        self.assertFalse(rt.in_signal_window(datetime(2026, 12, 15, 4, 1, 29, tzinfo=timezone.utc).timestamp()))
        self.assertFalse(rt.in_signal_window(datetime(2026, 12, 15, 4, 10, tzinfo=timezone.utc).timestamp()))
        self.assertTrue(rt.in_signal_window(datetime(2026, 12, 15, 4, 9, 59, tzinfo=timezone.utc).timestamp()))

    def test_limits_survive_restart(self):
        self.put(mirrors=[dict(inst=SUI, side=1, posSide='net', stop=None, status='open')])
        self.watcher().tick()
        self.clock.t += 60
        w2 = self.watcher()
        out = w2.tick()
        self.assertEqual([e['suppressed'] for e in out], ['cooldown'])
        self.assertEqual(len(w2.fired['trader']), 1)


class StaleTests(Base):
    def test_old_summary_does_nothing_but_logs(self):
        self.put(at=T0 - 1300, mirrors=[dict(inst=SUI, side=1, posSide='net', stop=None, status='open')])
        w = self.watcher()
        self.assertEqual(w.tick(), [])
        self.assertEqual(self.step(w, 3), [])
        ev = self.events()
        self.assertEqual([(e['type'], e['reason']) for e in ev], [('stale', 'summary_old')])  # logged once, not every poll
        st = json.loads((self.state / rt.STATUS).read_text())
        self.assertFalse(st['summary_ok']); self.assertEqual(st['stale'], 'summary_old')

    def test_missing_summary(self):
        w = self.watcher()
        self.assertEqual(w.tick(), [])
        self.assertEqual(self.events()[0]['reason'], 'summary_missing')

    def test_no_price_for_30s(self):
        self.put(mirrors=[dict(inst=SUI, side=1, posSide='net', stop=None, status='open')])
        w = self.watcher(); w.tick()
        self.feed.fail = True
        self.assertEqual(self.step(w, rt.KEY_COOLDOWN_S), [])   # price 1800 s old → stale, cooldown over but no decision
        self.assertEqual(self.events()[-1]['reason'], 'prices_missing')
        self.feed.fail = False
        out = self.step(w, 3)
        self.assertEqual([e['type'] for e in out], ['stop_missing'])
        self.assertIn('fresh', [e['type'] for e in self.events()])

    def test_short_price_gap_is_tolerated(self):
        self.put(mirrors=[dict(inst=SUI, side=1, posSide='net', stop=None, status='open')])
        w = self.watcher(); w.tick()
        self.feed.fail = True
        self.step(w, rt.KEY_COOLDOWN_S - 30)                # ignored: stale (no price for 1770 s)
        self.feed.fail = False; self.step(w, 5); self.feed.fail = True
        out = self.step(w, 25)
        self.assertEqual([e['type'] for e in out], ['stop_missing'])


class ShadowTriggerTests(Base):
    def all_triggers(self, env):
        self.put(mirrors=[dict(inst=SUI, side=1, posSide='net', stop=None, status='open')])
        w = self.watcher(env)
        w.tick()
        self.step(w, 120, BTC_USDT_SWAP=102000.0)
        return w

    def test_shadow_never_writes_a_trigger_file(self):
        w = self.all_triggers({})
        self.assertEqual(w.mode, 'shadow')
        ev = [e for e in self.events() if e.get('would_trigger')]
        self.assertEqual({e['target'] for e in ev}, {'trader', 'supervisor'})
        self.assertTrue(all(e['mode'] == 'shadow' for e in self.events()))
        names = {p.name for p in self.state.iterdir()}
        self.assertFalse(names & set(rt.TRIGGER_FILE.values()), names)
        self.assertFalse(w.fire('trader', T0, []))
        self.assertFalse((self.state / 'trigger').exists())

    def test_invalid_mode_is_shadow(self):
        self.all_triggers({'OKX_RT_MODE': 'yes'})
        self.assertFalse((self.state / 'trigger').exists())

    def test_trigger_mode_writes_the_files(self):
        self.all_triggers({'OKX_RT_MODE': 'trigger'})
        t = json.loads((self.state / 'trigger').read_text())
        self.assertEqual(t['types'], ['stop_missing'])
        self.assertEqual(json.loads((self.state / 'trigger-supervisor').read_text())['types'], ['btc_shock'])
        self.assertTrue(all(e['mode'] == 'trigger' for e in self.events()))


class OutputTests(Base):
    def test_status_and_public_view(self):
        self.put(mirrors=[dict(inst=SUI, side=1, posSide='net', stop=None, status='open')])
        w = self.watcher(); w.tick()
        st = json.loads((self.state / rt.STATUS).read_text())
        self.assertEqual((st['mode'], st['count_day'], st['day'], st['would_trigger_today']), ('shadow', 'utc', '2026-12-15', 1))
        self.assertTrue(st['prices_ok']); self.assertEqual(st['last_event']['type'], 'stop_missing')
        self.assertEqual(st['est_equity'], 10000.0)
        v = rt.public_view(st)
        self.assertNotIn('est_equity', v)
        self.assertEqual(v['last_event']['inst'], SUI)
        self.assertIsNone(rt.public_view(None)); self.assertIsNone(rt.public_view({'updated_at': 'x', 'mode': 'evil'}))

    def test_logs_pass_the_secret_check(self):
        self.put(mirrors=[dict(inst=SUI, side=1, posSide='net', stop=3.95, live_dist=0.4, status='open')])
        w = self.watcher(); w.tick()
        self.step(w, 30, SUI_USDT_SWAP=3.96, ETH_USDT_SWAP=500.0, BTC_USDT_SWAP=103000.0)
        self.clock.t += 2000; self.step(w, 3)
        for name in (rt.EVENTS, rt.STATUS, rt.STATE):
            text = (self.state / name).read_text()
            self.assertEqual(live_sync.secret_problems(text, env={}), [], name)
            self.assertNotRegex(text, re.compile(r'https?://'))

    def test_log_rotation_is_bounded(self):
        w = self.watcher()
        with mock.patch.object(rt, 'MAX_LOG_BYTES', 2000):
            for i in range(200):
                w.append(dict(ts='2026-12-15T00:00:00Z', type='x', n=i))
        a, b = self.state / rt.EVENTS, self.state / (rt.EVENTS + '.1')
        self.assertTrue(b.exists())
        self.assertLess(a.stat().st_size + b.stat().st_size, 5000)
        self.assertEqual(sorted(p.name for p in self.state.iterdir() if p.name.startswith('events')), [rt.EVENTS, rt.EVENTS + '.1'])


if __name__ == '__main__':
    unittest.main()
