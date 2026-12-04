"""15-minute timeframe (execution 15-MINUTE TIMEFRAME, 2026-12-04): 15m bars are built and used correctly, and the
existing 1H / 4H / 1D system is unchanged."""
import json
import math
import random
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools' / 'evolve'))
sys.path.insert(0, str(ROOT / 'tools'))
import execution as X   # noqa: E402
import genome as G      # noqa: E402
import evolution as E   # noqa: E402
import paper as P       # noqa: E402
import data as D        # noqa: E402
import run as R         # noqa: E402

H = 3600_000
M15 = 15 * 60_000
T0 = 1_760_000_000_000 // (24 * H) * (24 * H)       # a UTC midnight


def rows_15m(n, seed=1, start=T0, skip=()):
    """Synthetic 15m candles [ts, o, h, l, c, v]: a random walk with some trend so every species fires."""
    rng, x, out = random.Random(seed), 100.0, []
    for k in range(n):
        ts = start + k * M15
        o = x
        x *= math.exp(rng.gauss(0, .004) + .002 * math.sin(k / 150))
        hi, lo = max(o, x) * (1 + abs(rng.gauss(0, .002))), min(o, x) * (1 - abs(rng.gauss(0, .002)))
        if ts not in skip:
            out.append([ts, o, hi, lo, x, 1000 * (1 + abs(rng.gauss(0, 1)))])
    return out


def to_series(rows, inst='BTC-USDT-SWAP', bar_ms=H):
    return X.Series(inst, [r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows], [r[3] for r in rows],
                    [r[4] for r in rows], [r[5] for r in rows], bar_ms=bar_ms)


def hourly_from(rows):
    """What OKX's 1H candles are: complete hours of the 15m rows (open first, high max, low min, close last, volume sum)."""
    by = {}
    for r in rows:
        by.setdefault(r[0] // H * H, []).append(r)
    return [[t, g[0][1], max(r[2] for r in g), min(r[3] for r in g), g[-1][4], sum(r[5] for r in g)]
            for t, g in sorted(by.items()) if len(g) == 4]


def market(n=4 * 24 * 40, bar='15m'):
    out = {}
    for k, inst in enumerate(D.INSTRUMENTS[:3]):
        rows = rows_15m(n, seed=k + 3)
        out[inst] = to_series(rows, inst, M15) if bar == '15m' else to_series(hourly_from(rows), inst, H)
    for inst, s in out.items():
        if inst != D.REF:
            s.ref = out[D.REF]
    return out


def genes(**kw):
    g = G.fix(dict(species='trend', direction='both', tf=1, lookback=20, threshold=2, expand=2, fast=8, slow=30, vol_mult=3,
                   rs_th=.05, stop_atr=2, target_rr=2, max_hold=24, trail=0, risk=.05, leverage=5, vol_min=.3, vol_max=4.0))
    g.update(kw)
    return g


def old_tf(self, hours):
    """Series.tf as it was before the 15m change (1H base only), kept here to pin that 1H / 4H / 1D bars are unchanged."""
    groups, cur = [], None
    for i, t in enumerate(self.ts):
        k = t // (hours * H)
        if cur is None or cur[0] != k:
            cur = [k, i, i]; groups.append(cur)
        else:
            cur[2] = i
    full = [(a, b) for k, a, b in groups if b - a + 1 == hours and self.ts[b] - self.ts[a] == (hours - 1) * H]
    closes_at = [-1] * self.n
    for j, (a, b) in enumerate(full):
        closes_at[b] = j
    return ([self.ts[a] for a, b in full], [self.o[a] for a, b in full], [max(self.h[a:b + 1]) for a, b in full],
            [min(self.l[a:b + 1]) for a, b in full], [self.c[b] for a, b in full], [sum(self.v[a:b + 1]) for a, b in full]), closes_at


def ohlcv(s):
    return s.ts, s.o, s.h, s.l, s.c, s.v


class BarsTests(unittest.TestCase):
    def test_hourly_base_timeframes_are_exactly_as_before(self):
        rows = hourly_from(rows_15m(4 * 24 * 30, skip={T0 + 5 * H + 30 * 60_000}))   # one missing 15m bar = one missing hour
        s = to_series(rows)
        for hours in (4, 24):
            bars, closes_at, _ = s.tf(hours)
            ref, ref_closes = old_tf(s, hours)
            self.assertEqual(ohlcv(bars), ref); self.assertEqual(closes_at, ref_closes)
            self.assertEqual(bars.bar_ms, hours * H)
        self.assertIs(s.tf(1)[0], s); self.assertEqual(s.bar_ms, H)

    def test_15m_on_hourly_data_has_no_bars_and_never_signals(self):
        sr = market(bar='1H')
        bars, closes_at, last = sr[D.REF].tf(.25)
        self.assertEqual(bars.n, 0); self.assertEqual(set(closes_at), {-1}); self.assertEqual(set(last), {-1})
        g = genes(tf=.25)
        self.assertEqual(X.signal_sets(g, sr), ({}, {}))
        self.assertTrue(all(X.signal(g, sr[D.REF], i) == 0 for i in range(sr[D.REF].n)))
        self.assertEqual(X.simulate(g, sr, 0, sr[D.REF].n)['trades'], [])

    def test_15m_base_builds_hours_like_okx_and_skips_incomplete_ones(self):
        gap = T0 + 7 * H + 15 * 60_000
        rows = rows_15m(4 * 24 * 10, skip={gap})
        s15 = to_series(rows, bar_ms=M15)
        self.assertIs(s15.tf(.25)[0], s15)
        hours, closes_at, last = s15.tf(1)
        want = hourly_from(rows)
        self.assertEqual(ohlcv(hours), tuple(list(c) for c in zip(*want)))
        self.assertNotIn(T0 + 7 * H, hours.ts)                         # the hour with a missing 15m bar is not a bar
        for j, t in enumerate(hours.ts):                               # each hour closes with its 4th 15m bar
            i = s15.ts.index(t + 45 * 60_000)
            self.assertEqual(closes_at[i], j); self.assertEqual(last[i], j)
        self.assertEqual(sum(1 for c in closes_at if c >= 0), hours.n)
        # 4H / 1D from 15m = 4H / 1D from the matching 1H candles
        s1 = to_series(want)
        for h in (4, 24):
            a, b = s15.tf(h)[0], s1.tf(h)[0]
            self.assertEqual(ohlcv(a)[:5], ohlcv(b)[:5])
            for x, y in zip(a.v, b.v):                                 # volume: the same sum in another order
                self.assertAlmostEqual(x, y, places=6)

    def test_hour_day_genomes_decide_at_the_same_closes_on_15m_and_1h_data(self):
        s15, s1 = market(4 * 24 * 40, '15m'), market(4 * 24 * 40, '1H')
        for tf in (1, 4, 24):
            for sp in G.SPECIES:
                g = genes(tf=tf, species=sp, lookback=12, expand=1.5, vol_mult=1.6, threshold=1.2, rs_th=.02)
                r15, r1 = X.reversals(g, s15), X.reversals(g, s1)     # species signals before the base-bar volatility filter
                close15 = {(s15[D.REF].ts[i] + M15, inst, d) for i, m in r15.items() for inst, d in m.items()}
                close1 = {(s1[D.REF].ts[i] + H, inst, d) for i, m in r1.items() for inst, d in m.items()}
                self.assertEqual(close15, close1, (tf, sp))
                if tf == 1 and sp == 'trend':
                    self.assertTrue(close1)

    def test_15m_genome_signals_on_every_15m_close_and_fills_on_15m_bars(self):
        sr = market()
        g = genes(tf=.25, fast=6, slow=24)
        ev = X.entries(g, sr)
        self.assertTrue(ev)
        s = sr[D.REF]
        self.assertTrue(any(s.ts[i] % H != 0 for i in ev))           # decided on 15m closes, not only on whole hours
        for i, sigs in ev.items():                                   # the fast path = signal() / stop_distance() bar by bar
            for inst, d, dist in sigs:
                self.assertEqual(X.signal(g, sr[inst], i), d)
                self.assertAlmostEqual(dist, X.stop_distance(g, sr[inst], i))
                self.assertAlmostEqual(dist, g['stop_atr'] * sr[inst].atr()[i])
        res = X.simulate(g, sr, 200, s.n)
        self.assertTrue(res['trades'])
        self.assertTrue(all(t['opened'] % M15 == 0 for t in res['trades']))
        self.assertTrue(any(t['opened'] % H != 0 for t in res['trades']))    # fills at 15m opens
        first = res['trades'][0]
        i = s.ts.index(first['opened'])
        self.assertIn(first['inst'], [x[0] for x in ev.get(i - 1, [])])     # signal on the previous 15m close


class GenomeTests(unittest.TestCase):
    def test_hourly_draws_are_unchanged(self):
        def old_random(rng, species=None):
            g = {}
            for k, (kind, lo, hi) in G.GENES.items():
                g[k] = rng.choice(lo) if kind == 'choice' else rng.randint(lo, hi) if kind == 'int' else rng.uniform(lo, hi)
            if species:
                g['species'] = species
            return G.fix(g)
        a, b = random.Random(5), random.Random(5)
        for k in range(300):
            self.assertEqual(G.random_genome(a, G.SPECIES[k % 6]), old_random(b, G.SPECIES[k % 6]))
        self.assertEqual(G.GENES['tf'][1], [1, 4, 24]); self.assertEqual(G.tf_choices('1H'), [1, 4, 24])
        rng = random.Random(1)
        self.assertTrue(all(G.random_genome(rng)['tf'] in (1, 4, 24) for _ in range(300)))
        self.assertTrue(all(G.mutate(genes(), rng, rate=1)['tf'] in (1, 4, 24) for _ in range(300)))

    def test_15m_lab_draws_15m_and_describes_it(self):
        rng = random.Random(2)
        tfs = {G.random_genome(rng, tfs=G.tf_choices('15m'))['tf'] for _ in range(200)}
        self.assertEqual(tfs, {.25, 1, 4, 24})
        self.assertIn(.25, {G.mutate(genes(), rng, rate=1, tfs=G.tf_choices('15m'))['tf'] for _ in range(200)})
        g = genes(tf=.25)
        self.assertEqual(G.fix(dict(g))['tf'], .25)
        self.assertIn('15 分钟', G.describe(g))
        self.assertIn('1 小时', G.describe(genes(tf=1)))


class DataTests(unittest.TestCase):
    def fake(self, now, bar_ms, n):
        okx = {H: '1H', M15: '15m'}[bar_ms]
        rows = [[str(now // bar_ms * bar_ms - (k + 1) * bar_ms), '1', '1.1', '.9', '1', '0', '0', '5', '1'] for k in range(n)]
        calls = []

        def get(path):
            calls.append(path)
            assert f'bar={okx}&' in path, path
            if path.startswith('market/candles'):
                return [[str(now // bar_ms * bar_ms), '1', '1', '1', '1', '0', '0', '0', '0']] + rows[:300]
            after = int(path.split('after=')[1].split('&')[0])
            return [r for r in rows if int(r[0]) < after][:100]
        return get, calls

    def test_15m_candles_fetch_and_cache_separately(self):
        now = T0 + 200 * 24 * H
        with tempfile.TemporaryDirectory() as tmp:
            get, calls = self.fake(now, M15, 4 * 24 * 130)
            rows = D.update_candles(tmp, 'BTC-USDT-SWAP', now, get, bar='15m')
            self.assertEqual(rows[-1][0], now - M15)
            self.assertGreaterEqual(rows[0][0], now - 120 * 24 * H)            # 15m window: 120 days
            self.assertTrue(all(b[0] - a[0] == M15 for a, b in zip(rows, rows[1:])))
            self.assertEqual(json.loads((Path(tmp) / 'BTC-USDT-SWAP.json').read_text())['bar'], '15m')
            get2, calls2 = self.fake(now + 2 * M15, M15, 4 * 24 * 130 + 2)
            self.assertEqual(D.update_candles(tmp, 'BTC-USDT-SWAP', now + 2 * M15, get2, bar='15m')[-1][0], now + M15)
            self.assertEqual(len(calls2), 1)                                    # incremental: no paging
            # a 1H run pointed at that directory does not reuse the 15m rows
            get3, _ = self.fake(now, H, 24 * 400)
            rows1 = D.update_candles(tmp, 'BTC-USDT-SWAP', now, get3)
            self.assertTrue(all(b[0] - a[0] == H for a, b in zip(rows1, rows1[1:])))
        self.assertEqual(D.out_dir('1H'), 'evolve'); self.assertEqual(D.out_dir('15m'), 'evolve-15m')

    def test_15m_series_split_and_volatility_use_the_same_time_spans(self):
        s15, s1 = market(), market(bar='1H')
        self.assertEqual(D.split(s1)[0], min(D.WARMUP, s1[D.REF].n // 10))
        self.assertEqual(D.split(s15)[0], min(D.WARMUP * 4, s15[D.REF].n // 10))
        got = D.assemble({k: [[t, o, h, l, c, v] for t, o, h, l, c, v in zip(*ohlcv(s))] for k, s in s15.items()}, {}, {}, False, bar_ms=M15)
        self.assertTrue(all(s.bar_ms == M15 for s in got.values()))
        self.assertIs(got['ETH-USDT-SWAP'].ref, got[D.REF])
        self.assertEqual(D.observe_volatility(s15)['per_inst'], D.observe_volatility(s15, bars=96)['per_inst'])
        self.assertEqual(D.observe_volatility(s1)['per_inst'], D.observe_volatility(s1, bars=24)['per_inst'])


class LabTests(unittest.TestCase):
    def test_paper_next_bar_rule_on_15m(self):
        self.assertEqual(P.effective_bar(T0 + 16 * 60_000, M15), T0 + 30 * 60_000)
        self.assertEqual(P.effective_bar(T0 + 16 * 60_000), T0 + H)        # 1H unchanged
        self.assertEqual(P.bar_ms(market()), M15); self.assertEqual(P.bar_ms(market(bar='1H')), H)

    def test_evolution_state_in_15m_mode(self):
        sr = market(4 * 24 * 25)
        split = D.split(sr)
        saved = E.POPULATION, E.ELITES, E.IMMIGRANTS
        self.addCleanup(lambda: (setattr(E, 'POPULATION', saved[0]), setattr(E, 'ELITES', saved[1]), setattr(E, 'IMMIGRANTS', saved[2])))
        E.POPULATION, E.ELITES, E.IMMIGRANTS = 24, 6, 2
        st = E.init_state(seed=3, series=sr, split=split, bar='15m')
        self.assertEqual(st['bar'], '15m')
        E.generation(st, sr, split, D.observe_volatility(sr))
        tfs = [n['genes']['tf'] for n in st['nodes'].values()]
        self.assertIn(.25, tfs)
        fifteen = [n for n in st['nodes'].values() if n['genes']['tf'] == .25]
        self.assertTrue(any(n['train']['trades'] > 0 for n in fifteen))
        self.assertNotIn('bar', E.init_state(seed=3, series=sr, split=split))     # the 1H state has no new key

    def test_run_15m_lab_writes_its_own_directory(self):
        now = T0 + 30 * 24 * H + 7 * 60_000

        def get(path):
            inst = path.split('instId=')[1].split('&')[0]
            assert 'bar=15m&' in path, path
            after = now // M15 * M15 if 'after=' not in path else int(path.split('after=')[1].split('&')[0])
            out = []
            for k in range(100 if 'history' in path else 300):
                ts = after - (k + 1) * M15
                if ts < now - 25 * 24 * H:
                    break
                r = random.Random(f'{inst}{ts}')
                x = 100 * math.exp(math.sin(ts / (H * 31) + len(inst)) * .08) * (1 + r.gauss(0, .002))
                out.append([str(ts), str(x), str(x * 1.003), str(x * .997), str(x * (1 + r.gauss(0, .001))), '0', '0', '100', '1'])
            return out
        saved = D.load_series.__defaults__, R.time.time
        self.addCleanup(lambda: (setattr(D.load_series, '__defaults__', saved[0]), setattr(R.time, 'time', saved[1])))
        D.load_series.__defaults__ = (get, D.INSTRUMENTS[:3], None)
        R.time.time = lambda: now / 1000
        with tempfile.TemporaryDirectory() as tmp:
            R.main(['--data', tmp, '--generations', '1', '--bar', '15m'])
            out = Path(tmp) / 'evolve-15m'
            self.assertFalse((Path(tmp) / 'evolve' / 'state.json').exists())      # the 1H system's files are not touched
            self.assertFalse((Path(tmp) / 'evolve' / 'signals.json').exists())
            dash = json.loads((out / 'dashboard.json').read_text())
            self.assertEqual(dash['data']['bar'], '15m'); self.assertIn(.25, dash['champion_rules']['short_tfs'])
            st = json.loads((out / 'state.json').read_text())
            self.assertEqual(st['bar'], '15m')
            self.assertEqual(st['paper']['account']['next_hour_from'], P.effective_bar(now, M15))   # next 15m bar
            self.assertTrue((out / 'signals.json').exists())
            self.assertTrue(any(json.loads(p.read_text())['bar'] == '15m' for p in (out / 'candles').glob('*.json')))


class TraderTests(unittest.TestCase):
    def test_trader_maps_15m_tf_to_okx_bar(self):
        import okx_demo_trader as T
        self.assertEqual(T.PRICE_OFF_LIVE_BAR[T.tf_key(.25)], '15m')
        for v, bar in ((1, '1H'), (4, '4H'), (24, '1Dutc'), ('4', '4H'), (4.0, '4H')):
            self.assertEqual(T.PRICE_OFF_LIVE_BAR[T.tf_key(v)], bar)


if __name__ == '__main__':
    unittest.main()
