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

    def test_local_summary_translation_and_heartbeat_no_openrouter(self):
        calls = []

        def caller(*a, **k):
            calls.append(a)
            raise AssertionError('OpenRouter must never be called')
        fetch = self.fetch({'ua': A, 'ub': B, 'uc': A})
        # First pass without local summary to obtain item ids; OpenRouter is not called and no fake Grok heartbeat is written
        first = nf.run(self.data, env={'DEEPSEEK_API_KEY': 'k'}, now=NOW, fetch=fetch, caller=caller, feeds=self.feeds())
        self.assertEqual(calls, [])
        self.assertFalse(first['ai']['ok'])
        self.assertFalse(first['shocks_checked'])
        self.assertFalse((self.data / 'okx_live' / 'grok_status.json').exists())

        # Write a fresh local summary file
        local_doc = {
            'schema_version': 1,
            'generated_at': nf.iso(NOW),
            'by': 'local-grok-agent',
            'summary': '整体偏空，资金流出主导短线情绪。',
            'mood': 'bearish',
            'items': {it['id']: {'zh': '中文' + str(i), 's': 'bearish'} for i, it in enumerate(first['items'])},
            'shocks': [],
        }
        (self.data / 'okx_live' / nf.LOCAL_SUMMARY_FILE).write_text(json.dumps(local_doc, ensure_ascii=False), encoding='utf-8')
        doc = nf.run(self.data, env={'DEEPSEEK_API_KEY': 'k'}, now=NOW, fetch=fetch, caller=caller, feeds=self.feeds())
        self.assertEqual(calls, [])
        self.assertEqual((doc['summary'], doc['mood'], doc['ai']['ok'], doc['ai']['mode'], doc['ai']['cost_usd']),
                         ('整体偏空，资金流出主导短线情绪。', 'bearish', True, 'local', 0.0))
        self.assertFalse(doc['summary_stale'])
        self.assertTrue(doc['shocks_checked'])
        self.assertTrue(all(it['title_zh'].startswith('中文') for it in doc['items']))
        g = json.loads((self.data / 'okx_live' / 'grok_status.json').read_text())
        self.assertEqual((g['kind'], g['mood']), ('news', 'bearish'))
        self.assertIn('整体偏空', g['summary'])

        # Next hour (within LOCAL_SUMMARY_MAX_AGE_H): still fresh, translations kept
        again = nf.run(self.data, env={'DEEPSEEK_API_KEY': 'k'}, now=NOW + dt.timedelta(hours=1), fetch=fetch, caller=caller, feeds=self.feeds())
        self.assertTrue(again['ai']['ok'])
        self.assertFalse(again['summary_stale'])
        self.assertTrue(all(it['title_zh'].startswith('中文') for it in again['items']))

    def test_missing_or_stale_local_summary_marks_unhealthy_and_shocks_unchecked(self):
        calls = []

        def caller(*a, **k):
            calls.append(a)
            raise AssertionError('OpenRouter must never be called')
        fetch = self.fetch({'ua': A, 'ub': B, 'uc': A})
        # Missing local summary -> raw headlines, ai_ok=False, shocks_checked=False, no heartbeat
        doc = nf.run(self.data, env={'DEEPSEEK_API_KEY': 'k'}, now=NOW, fetch=fetch, caller=caller, feeds=self.feeds())
        self.assertEqual(calls, [])
        self.assertFalse(doc['ai']['ok'])
        self.assertEqual(len(doc['items']), 3)
        self.assertNotIn('title_zh', doc['items'][0])
        view = nf.public_view(doc)
        self.assertEqual(len(view['items']), 3)
        self.assertFalse(view['ai_ok'])
        self.assertFalse(view['shocks_checked'])
        self.assertTrue(view['ai_error'])

        # Stale local summary (> 12h old) -> summary_stale=True, shocks_checked=False
        stale_doc = {
            'schema_version': 1,
            'generated_at': nf.iso(NOW - dt.timedelta(hours=nf.LOCAL_SUMMARY_MAX_AGE_H + 1)),
            'by': 'local-grok-agent',
            'summary': '旧摘要',
            'mood': 'neutral',
            'items': {},
            'shocks': [],
        }
        (self.data / 'okx_live' / nf.LOCAL_SUMMARY_FILE).write_text(json.dumps(stale_doc, ensure_ascii=False), encoding='utf-8')
        doc2 = nf.run(self.data, env={}, now=NOW, fetch=fetch, caller=caller, feeds=self.feeds())
        self.assertFalse(doc2['ai']['ok'])
        self.assertFalse(doc2['shocks_checked'])
        self.assertIn('过时', doc2['ai']['error'])
        view2 = nf.public_view(doc2)
        self.assertFalse(view2['ai_ok'])
        self.assertFalse(view2['shocks_checked'])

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


class Ug116SummaryTests(unittest.TestCase):
    """UG-116 今日新闻摘要: counts/probabilities, headline-recap dedupe, 重大冲击. The shock headline is TEST DATA."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        (self.data / 'okx_live').mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_stats_from_sentiment_counts(self):
        items = [dict(title='a', sentiment='bearish')] * 9 + [dict(title='b', sentiment='bullish')] * 3 + [dict(title='c', sentiment='neutral')] * 2
        s = nf.news_stats(items)
        self.assertEqual((s['total'], s['bearish'], s['bullish'], s['neutral']), (14, 9, 3, 2))
        self.assertEqual((s['short_pct'], s['long_pct'], s['bearish_mood_pct'], s['ratio']), (75, 25, 75, '9:3'))
        z = nf.news_stats([dict(title='c', sentiment='neutral')])
        self.assertIsNone(z['short_pct'])
        self.assertIsNone(z['ratio'])

    def test_summary_drops_leading_top_headline_recap(self):
        items = [dict(title='Cyprus Operation Breaks Up $52M Crypto Investment Scam', title_zh='塞浦路斯捣毁5200万美元加密投资骗局，受害者2600人')]
        out = nf.judgment_summary('塞浦路斯破获5200万美元加密骗局，欧盟警示避开无牌机构，整体偏空。', items)
        self.assertEqual(out, '欧盟警示避开无牌机构，整体偏空。')
        self.assertEqual(nf.judgment_summary('整体偏空，监管压力主导。', items), '整体偏空，监管压力主导。')

    def test_shock_fixture_detected_and_checked_against_okx(self):
        # TEST DATA: fake shock headline, not real news
        shock_title = "AI breaks Bitcoin's cryptography, BTC and ETH crash 20%"
        feed = rss([(shock_title, 'https://t.example/shock', 'Tue, 15 Dec 2026 00:50:00 +0000', ''),
                    ('Solana ETF sees outflows', 'https://t.example/2', 'Tue, 15 Dec 2026 00:10:00 +0000', ''),
                    ('Exchange launches new staking product', 'https://t.example/3', 'Tue, 15 Dec 2026 00:05:00 +0000', '')]).decode()
        fetch = lambda url, *a, **k: feed.encode()
        tick = lambda url, *a, **k: json.dumps({'data': [
            {'instId': 'BTC-USDT-SWAP', 'last': '80', 'open24h': '100'},
            {'instId': 'ETH-USDT-SWAP', 'last': '81', 'open24h': '100'}]}).encode()

        seed = nf.run(self.data, env={}, now=NOW, fetch=fetch, use_ai=False,
                      feeds=(('T', 'https://t.example/rss'),), ticker_fetch=tick)
        shock_item = next(it for it in seed['items'] if 'cryptography' in it['title'])
        local_doc = {
            'schema_version': 1,
            'generated_at': nf.iso(NOW),
            'by': 'local-grok-agent',
            'summary': '整体偏空，安全事件主导。',
            'mood': 'bearish',
            'items': {it['id']: {'zh': '测试标题' + str(i), 's': 'bearish' if ('crash' in it['title'] or 'outflows' in it['title']) else 'neutral'}
                      for i, it in enumerate(seed['items'])},
            'shocks': [{'id': shock_item['id'], 'event': 'AI 破解比特币加密算法，BTC 与 ETH 暴跌', 'coins': ['BTC', 'ETH'], 'direction': 'down', 'est_move_pct': 20}],
        }
        (self.data / 'okx_live' / nf.LOCAL_SUMMARY_FILE).write_text(json.dumps(local_doc, ensure_ascii=False), encoding='utf-8')
        doc = nf.run(self.data, env={}, now=NOW, fetch=fetch,
                     feeds=(('T', 'https://t.example/rss'),), ticker_fetch=tick)
        self.assertEqual(len(doc['shocks']), 1)
        sh = doc['shocks'][0]
        self.assertEqual((sh['coins'], sh['direction'], sh['est_move_pct']), (['BTC', 'ETH'], 'down', 20.0))
        self.assertEqual(sh['actual_24h'], {'BTC': -20.0, 'ETH': -19.0})
        self.assertEqual(sh['id'], doc['items'][0]['id'])
        view = nf.public_view(doc)
        self.assertTrue(view['shocks_checked'])
        self.assertEqual(view['shocks'][0]['event'], 'AI 破解比特币加密算法，BTC 与 ETH 暴跌')
        self.assertEqual(view['stats']['ratio'], '2:0')

    def test_invalid_shocks_dropped(self):
        batch = [dict(id='abc123', title='x')]
        self.assertEqual(nf.parse_shocks([{'i': 5, 'event': 'e', 'direction': 'down', 'est_move_pct': 20},
                                          {'i': 0, 'event': '', 'direction': 'down', 'est_move_pct': 20},
                                          {'i': 0, 'event': 'e', 'direction': 'sideways', 'est_move_pct': 20}], batch), [])
