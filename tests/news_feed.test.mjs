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

// UG-116 — TEST DATA fixture: fake shock headline "AI breaks Bitcoin's cryptography, BTC and ETH crash 20%"
test('UG-116: 重大冲击 first and highlighted, stats + probabilities, shock item not repeated in the list', () => {
  const shockItems = [{ ...items[0], id: 'shock001', title: "AI breaks Bitcoin's cryptography, BTC and ETH crash 20%", title_zh: 'AI 破解比特币加密算法，BTC 和 ETH 暴跌 20%', sentiment: 'bearish' }, ...items.slice(1)];
  const f = { ...feed, items: shockItems, summary: '整体偏空，安全事件主导。', shocks_checked: true,
    shocks: [{ id: 'shock001', event: 'AI 破解比特币加密算法，BTC 与 ETH 暴跌', coins: ['BTC', 'ETH'], direction: 'down', est_move_pct: 20, actual_24h: { BTC: -3.1 } }] };
  const news = grokDrawerMarkup(grokMascot(snap(f), NOW), [], NOW).split('data-section="news"')[1].split('</section>')[0];
  assert.match(news, /class="news-shock"/);
  assert.ok(news.indexOf('重大冲击') < news.indexOf('news-stats'));
  assert.ok(news.indexOf('news-stats') < news.indexOf('整体偏空，安全事件主导。'));
  assert.match(news, /AI 预估 -20%/);
  assert.match(news, /BTC -3\.1%、ETH 暂无/);
  assert.equal((news.match(/AI 破解比特币加密算法/g) || []).length, 1);
  const bear = shockItems.filter(i => i.sentiment === 'bearish').length, bull = shockItems.filter(i => i.sentiment === 'bullish').length;
  assert.ok(news.includes(`利空 <b class="down">${bear}</b>`));
  assert.match(news, /市场情绪偏空的概率/);
  assert.match(news, /做多的概率/);
  assert.match(news, /做空的概率/);
  assert.ok(news.includes(`利空:利多 <b>${bear}:${bull}</b>`));
});

test('UG-116: checked with no shocks shows the quiet line; both-zero probabilities show 暂无', () => {
  const none = grokDrawerMarkup(grokMascot(snap({ ...feed, shocks_checked: true, shocks: [] }), NOW), [], NOW);
  assert.match(none, /今日无重大冲击/);
  const neutral = grokDrawerMarkup(grokMascot(snap({ ...feed, items: items.map(i => ({ ...i, sentiment: 'neutral' })) }), NOW), [], NOW);
  assert.match(neutral, /做空的概率 <b class="down">暂无<\/b>/);
  assert.doesNotMatch(neutral, /重大冲击/);
});

// UG-116b three-segment sentiment bar
test('UG-116b: stacked bar 利空 red / 中性 yellow / 利多 green, largest-remainder labels sum to 100', async () => {
  const { newsProbBarMarkup, largestRemainder } = await import('../assets/mascot.mjs');
  assert.deepEqual(largestRemainder([28, 25, 7]), [47, 42, 11]);
  const mk = (bear, neu, bull) => [...Array(bear).fill({ title: 'a', sentiment: 'bearish' }), ...Array(neu).fill({ title: 'n', sentiment: 'neutral' }), ...Array(bull).fill({ title: 'b', sentiment: 'bullish' })];
  const html = newsProbBarMarkup(mk(28, 25, 7));
  assert.match(html, /role="img" aria-label="利空 28 条，47%；中性 25 条，42%；利多 7 条，11%；共 60 条"/);
  assert.match(html, /news-prob-seg bear" style="width:46.67%"><span class="news-prob-lbl">利空 47%/);
  assert.match(html, /news-prob-seg neutral" style="width:41.67%"><span class="news-prob-lbl">中性 42%/);
  assert.match(html, /news-prob-seg bull" style="width:11.67%"><\/span>/);
  assert.match(html, /news-prob-key bull"><i aria-hidden="true"><\/i>利多 11%/);   // narrow segment: label outside
  assert.match(newsProbBarMarkup([{ title: 'x' }]), /news-prob-bar empty.*暂无/);
  const news = grokDrawerMarkup(grokMascot(snap(feed), NOW), [], NOW).split('data-section="news"')[1].split('</section>')[0];
  assert.ok(news.indexOf('news-prob-bar') < news.indexOf('news-counts'));
  assert.match(news, /做空的概率/);
});
