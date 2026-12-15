"""tools/news_feed.py (hourly news feed) and its use by the AI entry gate (news.json → gate news). No network."""
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ai_supervisor as sup  # noqa: E402
import news_feed as nf  # noqa: E402

NOW = dt.datetime(2026, 12, 15, 1, 20, tzinfo=dt.timezone.utc)


def rss(rows):
    items = ''.join(f'<item><title>{t}</title><link>{u}</link><pubDate>{d}</pubDate><description>{desc}</description></item>'
                    for t, u, d, desc in rows)
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>{items}</channel></rss>'.encode()


A = rss([('Bitcoin slips below $47K as stocks rise', 'https://a.example/1', 'Tue, 15 Dec 2026 00:50:00 +0000', 'btc'),
         ('Solana ETF sees outflows', 'https://a.example/2', 'Mon, 14 Dec 2026 20:00:00 +0000', ''),
         ('Old story', 'https://a.example/old', 'Sun, 13 Dec 2026 20:00:00 +0000', '')])
B = rss([('Bitcoin slips below $47K as stocks rise!', 'https://b.example/dup', 'Tue, 15 Dec 2026 00:40:00 +0000', ''),
         ('Hyperliquid (HYPE) price flat', 'https://b.example/3', 'Tue, 15 Dec 2026 00:10:00 +0000', 'Ethereum and Solana')])


class FeedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        (self.data / 'okx_live').mkdir()
        (self.data / 'evolve').mkdir()
        (self.data / 'evolve' / 'signals.json').write_text(json.dumps({'instruments': ['BTC-USDT-SWAP', 'HYPE-USDT-SWAP', 'H-USDT-SWAP']}))

    def tearDown(self):
        self.tmp.cleanup()

    def fetch(self, mapping):
        def f(url, *a, **k):
            v = mapping[url]
            if isinstance(v, Exception):
                raise v
            return v
        return f

    def feeds(self):
        return (('A', 'ua'), ('B', 'ub'), ('C', 'uc'))

    def test_fetch_dedupe_24h_and_coin_tags(self):
        fetch = self.fetch({'ua': A, 'ub': B, 'uc': OSError('down')})
        doc = nf.run(self.data, env={}, now=NOW, fetch=fetch, use_ai=False, feeds=self.feeds())
        titles = [it['title'] for it in doc['items']]
        self.assertEqual(titles, ['Bitcoin slips below $47K as stocks rise', 'Hyperliquid (HYPE) price flat', 'Solana ETF sees outflows'])
        self.assertEqual(doc['items'][0]['coins'], ['BTC'])
        self.assertEqual(doc['items'][1]['coins'], ['HYPE'])            # 'H' is not matched inside HYPE; description ignored
        self.assertEqual(doc['items'][2]['coins'], ['SOL'])
        self.assertEqual(doc['items'][0]['url'], 'https://a.example/1')
        self.assertEqual([s['ok'] for s in doc['sources']], [True, True, False])
        self.assertEqual((self.data / 'okx_live' / 'news.json').stat().st_mode & 0o777, 0o600)

    def test_ai_summary_translation_and_heartbeat(self):
        calls = []

        def caller(messages, key, model, base):
            calls.append(model)
            payload = json.loads(messages[1]['content'].split('<headlines>')[1].split('</headlines>')[0])
            return json.dumps({'summary': 'BTC 跌破 4.7 万，市场偏空', 'mood': 'bearish',
                               'items': [{'i': p['i'], 'zh': '中文' + str(p['i']), 's': 'bearish'} for p in payload]}), {'cost': 0.004}, model
        fetch = self.fetch({'ua': A, 'ub': B, 'uc': A})
        doc = nf.run(self.data, env={'DEEPSEEK_API_KEY': 'k'}, now=NOW, fetch=fetch, caller=caller, feeds=self.feeds())
        self.assertEqual(calls, ['x-ai/grok-4.7'])
        self.assertEqual((doc['summary'], doc['mood'], doc['ai']['ok'], doc['ai']['cost_usd']), ('BTC 跌破 4.7 万，市场偏空', 'bearish', True, 0.004))
        self.assertTrue(all(it['title_zh'].startswith('中文') for it in doc['items']))
        g = json.loads((self.data / 'okx_live' / 'grok_status.json').read_text())
        self.assertEqual((g['kind'], g['mood']), ('news', 'bearish'))
        self.assertIn('BTC 跌破', g['summary'])
        # next hour: translations are reused, only new headlines go to the model
        seen = []

        def caller2(messages, key, model, base):
            seen.append(messages[1]['content'])
            return json.dumps({'summary': 's', 'mood': 'neutral', 'items': []}), {}, model
        nf.run(self.data, env={'DEEPSEEK_API_KEY': 'k'}, now=NOW + dt.timedelta(hours=1), fetch=fetch, caller=caller2, feeds=self.feeds())
        self.assertIn('Solana ETF sees outflows', seen[0])          # newest few always resent so the summary is current
        again = json.loads((self.data / 'okx_live' / 'news.json').read_text())
        self.assertTrue(all(it['title_zh'].startswith('中文') for it in again['items']))   # earlier translations kept

    def test_ai_failure_falls_back_to_deepseek_then_raw_headlines(self):
        models = []

        def caller(messages, key, model, base):
            models.append(model)
            raise nf.ModelError(model + ': HTTP 500')
        fetch = self.fetch({'ua': A, 'ub': B, 'uc': A})
        doc = nf.run(self.data, env={'DEEPSEEK_API_KEY': 'k', 'DEEPSEEK_MODEL': 'deepseek/deepseek-v4-flash'}, now=NOW,
                     fetch=fetch, caller=caller, feeds=self.feeds())
        self.assertEqual(models, ['x-ai/grok-4.7', 'deepseek/deepseek-v4-flash'])
        self.assertFalse(doc['ai']['ok'])
        self.assertEqual(len(doc['items']), 3)
        self.assertNotIn('title_zh', doc['items'][0])
        view = nf.public_view(doc)
        self.assertEqual(len(view['items']), 3)
        self.assertFalse(view['ai_ok'])

    def test_all_feeds_failing_keeps_previous_list(self):
        fetch = self.fetch({'ua': A, 'ub': B, 'uc': A})
        nf.run(self.data, env={}, now=NOW, fetch=fetch, use_ai=False, feeds=self.feeds())
        down = self.fetch({'ua': OSError(), 'ub': OSError(), 'uc': OSError()})
        doc = nf.run(self.data, env={}, now=NOW + dt.timedelta(hours=1), fetch=down, feeds=self.feeds())
        self.assertTrue(doc['stale_sources'])
        self.assertEqual(len(doc['items']), 3)

    def test_public_view_drops_bad_links(self):
        view = nf.public_view({'generated_at': nf.iso(NOW), 'items': [dict(id='abc123', title='t', url='javascript:alert(1)')]})
        self.assertNotIn('url', view['items'][0])


def feed_doc(now, items):
    return dict(schema_version=1, generated_at=sup.iso(now), summary='整体偏空', mood='bearish', items=items)


class GateNewsTests(unittest.TestCase):
    """The AI entry gate reads the hourly news.json (≤ 2 h old, last 6 h headlines) and falls back to RSS otherwise."""
    def setUp(self):
        import test_ai_supervisor as t
        self.t = t
        self.tmp = tempfile.TemporaryDirectory()
        self.live = Path(self.tmp.name)
        self.folder = self.live / 'ai_supervisor'
        self.folder.mkdir()
        (self.live / 'actions.jsonl').write_text('')
        self.asked = []
        self.now = t.NOW

    def tearDown(self):
        self.tmp.cleanup()

    def write_feed(self, age_h=0.3):
        iso = lambda h: sup.iso(self.now - dt.timedelta(hours=h))
        items = [dict(id='btc0000001', title='Bitcoin slips', title_zh='比特币下跌', source='A', published=iso(1), coins=['BTC'], sentiment='bearish'),
                 dict(id='sol0000001', title='Solana ETF outflows', title_zh='Solana ETF 资金流出', source='B', published=iso(2), coins=['SOL'], sentiment='bearish'),
                 dict(id='mkt0000001', title='Stablecoin rules', title_zh='稳定币新规', source='C', published=iso(0.5), coins=[], sentiment='neutral'),
                 dict(id='old0000001', title='Old news', source='C', published=iso(9), coins=['SOL'])]
        (self.live / 'news.json').write_text(json.dumps(feed_doc(self.now - dt.timedelta(hours=age_h), items)))

    def gate(self, answer):
        def call(messages, k):
            self.asked.append(messages)
            return json.dumps(answer), {}
        t = self.t
        mk = dict(t.GateSupervisionTests.calm(t.GateSupervisionTests), _api=t.CALM_API)
        return sup.EntryGate('k', settings=sup.gate_settings({}), caller=call, folder=self.folder,
                             market=lambda insts, deadline_s=0: json.loads(json.dumps(mk)),
                             news=lambda folder, now: sup.gate_news(folder, now, fetch=lambda f, n: {'items': [
                                 dict(title='RSS headline', source='R', published=sup.iso(n))], 'source': 'rss'}),
                             stats=lambda folder, now: t.stats_with())

    def review(self, gate):
        stub = self.t.GateSupervisionTests.Stub()
        p = dict(side=1, entry=100.0, stop=97.0, opened=stub.now_ms - 30 * 60_000, strategy='evolved', champion='c1', rank=2)
        return gate.review(stub, 'SOL|1', 'SOL-USDT-SWAP', p, 100.3, 106.0), stub

    def journal(self):
        return [json.loads(x) for x in (self.folder / 'journal.jsonl').read_text().splitlines()]

    def prompt_news(self):
        body = self.asked[-1][1]['content']
        return json.loads(body.split('<untrusted>')[1].split('</untrusted>')[0])['news']

    def test_fresh_feed_gives_coin_headlines_and_market_summary(self):
        self.write_feed()
        ans = dict(self.t.GateSupervisionTests.APPROVE, news={'impact': 'bearish', 'risk': 'low', 'headlines_used': [0], 'note_zh': 'x'})
        ok, stub = self.review(self.gate(ans))
        self.assertTrue(ok)
        n = self.prompt_news()
        self.assertEqual(n['market_summary'], '整体偏空')
        self.assertEqual(n['market_mood'], 'bearish')
        self.assertEqual([it['title'] for it in n['items']], ['Solana ETF 资金流出', '稳定币新规', '比特币下跌'])   # coin first, 9 h old dropped
        self.assertEqual(n['coin_headlines'], 1)
        row = self.journal()[-1]['news']
        self.assertEqual(row['source'], 'news.json')
        self.assertEqual(row['used_ids'], ['sol0000001'])
        short = sup.gate_short(self.journal()[-1])['ai_news']          # what the trader writes to the trade log
        self.assertIn('news.json', short)
        self.assertIn('sol0000001', short)

    def test_high_news_risk_still_rejects(self):
        self.write_feed()
        ans = dict(self.t.GateSupervisionTests.APPROVE, confidence=95, news={'impact': 'bearish', 'risk': 'high', 'headlines_used': [1], 'note_zh': '风险'})
        ok, stub = self.review(self.gate(ans))
        self.assertFalse(ok)
        self.assertIn('新闻风险高，改为拒绝', stub.logged[-1]['ai_reason'])

    def test_stale_or_missing_feed_falls_back_to_rss_and_logs_it(self):
        for setup in ('missing', 'stale'):
            if setup == 'stale':
                self.write_feed(age_h=3)
            ok, stub = self.review(self.gate(self.t.GateSupervisionTests.APPROVE))
            n = self.prompt_news()
            self.assertEqual([it['title'] for it in n['items']], ['RSS headline'], setup)
            self.assertIn('沿用原 RSS 新闻', n['fallback'])
            self.assertEqual(self.journal()[-1]['news']['source'], 'rss')
            self.assertIn('沿用 RSS', sup.gate_short(self.journal()[-1])['ai_news'])

    def test_feed_news_never_raises_on_broken_file(self):
        (self.live / 'news.json').write_text('{broken')
        self.assertIsNone(sup.feed_news(self.folder, self.now))
        self.assertEqual(sup.gate_news(self.folder, self.now, fetch=lambda f, n: {'items': []})['source'], 'rss')


if __name__ == '__main__':
    unittest.main()
