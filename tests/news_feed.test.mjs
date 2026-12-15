import test from 'node:test';
import assert from 'node:assert/strict';
import { grokMascot } from '../assets/live.mjs';
import { grokDrawerMarkup, pinTextFor, relTime, NEWS_TOP } from '../assets/mascot.mjs';

const NOW = Date.parse('2026-12-15T01:30:00Z');
const items = Array.from({ length: 20 }, (_, i) => ({ id: 'id' + String(i).padStart(4, '0'), title: 'Headline ' + i, title_zh: '标题 ' + i,
  source: 'Decrypt', url: i === 1 ? 'javascript:alert(1)' : 'https://decrypt.co/' + i, published: new Date(NOW - (i + 1) * 20 * 60000).toISOString(),
  coins: i % 2 ? ['BTC'] : [], sentiment: ['bearish', 'bullish', 'neutral'][i % 3] }));
const feed = { generated_at: '2026-12-15T01:20:00Z', summary: 'BTC 跌破 4.7 万，整体偏空', mood: 'bearish', summary_at: '2026-12-15T01:20:00Z',
  ai_ok: true, sources_ok: ['Decrypt', 'The Block'], sources_failed: ['CoinDesk'], items };
const snap = f => ({ ai_status: { grok: { ok: true, web_ok: true, last_delivery_at: '2026-12-15T01:20:00Z', history: [] }, deepseek: { ok: true } }, news_feed: f });

test('news card shows the AI summary, mood and the latest items with links, coins, sentiment and pins', () => {
  const info = grokMascot(snap(feed), NOW);
  assert.equal(info.feed.items.length, 20);
  const html = grokDrawerMarkup(info, [], NOW);
  const news = html.split('data-section="news"')[1].split('</section>')[0];
  assert.match(news, /BTC 跌破 4.7 万，整体偏空/);
  assert.match(news, /data-mood="bearish"/);
  assert.equal((news.split('news-more')[0].match(/class="news-item"/g) || []).length, NEWS_TOP);
  assert.equal((news.match(/class="news-item"/g) || []).length, 20);
  assert.match(news, /更多（过去 24 小时共 20 条）/);
  assert.ok(news.includes('<a href="https://decrypt.co/0" target="_blank" rel="noopener noreferrer">标题 0</a>'));
  assert.doesNotMatch(news, /javascript:/);
  assert.ok(news.includes('<span class="news-coin">BTC</span>'));
  assert.match(news, /data-sentiment="bullish"/);
  assert.match(news, /分钟前|小时前/);
  assert.match(news, /data-pin="n:id0000"/);
  assert.match(news, /暂不可用 CoinDesk/);
  assert.match(pinTextFor(info, 'n:id0003'), /^新闻 · 12\/15 07:10：标题 3（Decrypt）$/);
  assert.match(pinTextFor(info, 'card:news'), /今日新闻摘要 · BTC 跌破/);
});

test('without AI summary raw headlines are shown; without a feed the old delivery card stays', () => {
  const raw = { ...feed, summary: null, mood: null, ai_ok: false, items: items.map(({ title_zh, sentiment, ...r }) => r) };
  const news = grokDrawerMarkup(grokMascot(snap(raw), NOW), [], NOW).split('data-section="news"')[1].split('</section>')[0];
  assert.match(news, /AI 摘要暂不可用，以下为原始标题/);
  assert.match(news, /Headline 0/);
  const old = grokDrawerMarkup(grokMascot(snap(undefined), NOW), [], NOW).split('data-section="news"')[1].split('</section>')[0];
  assert.doesNotMatch(old, /news-list/);
});

test('relative time', () => {
  assert.equal(relTime(new Date(NOW - 5 * 60000).toISOString(), NOW), '5 分钟前');
  assert.equal(relTime(new Date(NOW - 3 * 3600000).toISOString(), NOW), '3 小时前');
});
