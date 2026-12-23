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
  assert.ok(news.indexOf('重大冲击') < news.indexOf('news-combined'));
  assert.ok(news.indexOf('news-combined') < news.indexOf('整体偏空，安全事件主导。'));
  assert.doesNotMatch(news, /news-stats/);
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
  assert.match(html, /news-prob-seg bear" data-name="利空" data-pct="47" style="width:46.67%"><span class="news-prob-lbl">利空 47%/);
  assert.match(html, /news-prob-seg neutral" data-name="中性" data-pct="42" style="width:41.67%"><span class="news-prob-lbl">中性 42%/);
  assert.match(html, /news-prob-seg bull" data-name="利多" data-pct="11" style="width:11.67%"><span class="news-prob-lbl">利多 11%<\/span>/);   // UG-158: label starts inside; fitNewsProbBar moves it out only if it cannot fit
  assert.match(html, /<p class="news-prob-legend" hidden><\/p>/);
  assert.match(newsProbBarMarkup([{ title: 'x' }]), /news-prob-bar empty.*暂无/);
  const news = grokDrawerMarkup(grokMascot(snap(feed), NOW), [], NOW).split('data-section="news"')[1].split('</section>')[0];
  assert.ok(news.indexOf('news-prob-bar') < news.indexOf('news-counts'));
  assert.match(news, /做空的概率/);
});

// UG-116c: combined block + earlier hourly judgments from the former 联网分析 list; 联网分析 section removed
test('UG-116c: 重大冲击 → combined block (bar → counts → probabilities → judgment → earlier judgments) → news list; no 联网分析 section', async () => {
  const hist = [
    { id: 'h0000000000a', kind: 'news', delivered_at: '2026-12-15T01:20:00Z', summary: '新闻摘要：BTC 跌破 4.7 万，整体偏空', mood: 'bearish' },
    { id: 'h0000000000b', kind: 'news', delivered_at: '2026-12-15T00:20:00Z', summary: '新闻摘要：判断 B', mood: 'bearish' },
    { id: 'h0000000000c', kind: 'evolution', delivered_at: '2026-12-15T00:10:00Z', summary: '策略进化复盘 C', mood: 'info' },
    { id: 'h0000000000d', kind: 'news', delivered_at: '2026-12-14T23:20:00Z', summary: '新闻摘要：判断 D', mood: 'neutral' },
    { id: 'h0000000000e', kind: 'news', delivered_at: '2026-12-14T22:20:00Z', summary: '新闻摘要：判断 E', mood: 'warning' },
    { id: 'h0000000000f', kind: 'news', delivered_at: '2026-12-14T21:20:00Z', summary: '新闻摘要：判断 F', mood: 'bullish' },
    { id: 'h00000000010', kind: 'news', delivered_at: '2026-12-14T20:20:00Z', summary: '新闻摘要：判断 G', mood: 'bearish' },
  ];
  const sn = snap(feed); sn.ai_status.grok.history = hist;
  const html = grokDrawerMarkup(grokMascot(sn, NOW), [], NOW);
  assert.doesNotMatch(html, /data-section="web"|<h3[^>]*>联网分析<\/h3>/);
  assert.deepEqual([...html.matchAll(/data-section="(\w+)"/g)].map(m => m[1]), ['news', 'heartbeat', 'pins']);
  const news = html.split('data-section="news"')[1].split('</section>')[0];
  const at = t => { const i = news.indexOf(t); assert.ok(i >= 0, 'missing ' + t); return i; };
  const order = ['news-combined', 'news-prob-bar', 'news-counts', 'news-probs', 'news-method', 'news-judgment', 'BTC 跌破 4.7 万，整体偏空', 'news-earlier"', '判断 B', 'class="news-list"', 'news-foot', 'news-other'];
  for (let i = 1; i < order.length; i++) assert.ok(at(order[i - 1]) < at(order[i]), order[i - 1] + ' before ' + order[i]);
  // current judgment (identical delivery, ignoring the 新闻摘要： prefix) is not repeated
  assert.equal((news.match(/BTC 跌破 4.7 万，整体偏空/g) || []).length, 1);
  // latest 3 earlier judgments visible, the rest folded under 更早的判断
  const visible = news.split('news-earlier-more')[0];
  for (const t of ['判断 B', '判断 D', '判断 E']) assert.ok(visible.includes(t), t);
  assert.ok(!visible.includes('判断 F'));
  assert.match(news, /<details class="news-earlier-more"><summary>更早的判断（2）<\/summary>/);
  assert.ok(at('判断 F') < at('判断 G'));                                  // newest first
  assert.match(news, /data-pin="d:h0000000000b"/);                          // earlier judgments stay pinnable
  // non-news delivery kept in collapsed 其他 AI 交付
  assert.match(news, /<details class="news-other"><summary>其他 AI 交付（1）<\/summary>/);
  assert.match(news, /策略进化复盘 C/);
  // open state survives refreshes
  const open = grokDrawerMarkup(grokMascot(sn, NOW), [], NOW, [], { earlier: true, other: true }).split('data-section="news"')[1];
  assert.match(open, /<details class="news-earlier-more" open>/);
  assert.match(open, /<details class="news-other" open>/);
});

test('UG-116c: legend lists only the segments whose label did not fit', async () => {
  const { newsProbBarMarkup } = await import('../assets/mascot.mjs');
  const mk = (bear, neu, bull) => [...Array(bear).fill({ title: 'a', sentiment: 'bearish' }), ...Array(neu).fill({ title: 'n', sentiment: 'neutral' }), ...Array(bull).fill({ title: 'b', sentiment: 'bullish' })];
  const html = newsProbBarMarkup(mk(28, 25, 7));
  // UG-158: the legend is filled after layout by fitNewsProbBar, only for labels that cannot fit inside their segment.
  assert.match(html, /<p class="news-prob-legend" hidden><\/p>/);
  assert.doesNotMatch(html, /news-prob-key/);
  const mid = newsProbBarMarkup(mk(15, 31, 14));   // 利空 25% / 中性 52% / 利多 23%: every label starts inside its segment
  for (const k of ['利空', '中性', '利多']) assert.match(mid, new RegExp('<span class="news-prob-lbl">' + k + ' \\d+%</span>'));
});

test('UG-145: unavailable or stale summary warns clearly, hides fake 今日无重大冲击, and marks Grok node unhealthy', async () => {
  const { aiNodes } = await import('../assets/live.mjs');
  const staleFeed = {
    ...feed,
    ai_ok: false,
    summary_stale: true,
    shocks_checked: true,
    shocks: [],
    ai_error: '本地摘要已过时（超过 12 小时未更新，等待本地助手更新）',
  };
  const s = snap(staleFeed);
  const nodes = aiNodes(s, NOW);
  const grok = nodes.find(n => n.id === 'grok');
  assert.equal(grok.ok, false);
  assert.match(grok.reason, /本地摘要已过时/);
  const html = grokDrawerMarkup({ ...grokMascot(s, NOW), nodes }, [], NOW);
  assert.doesNotMatch(html, /今日无重大冲击/);
  assert.match(html, /重大冲击未检查/);
  assert.match(html, /news-warn/);
  assert.match(html, /data-node="grok" data-state="bad"/);
});

test('UG-145: earlier judgments hide OpenRouter failure placeholders and keep real earlier judgments', async () => {
  const base = grokMascot(snap(feed), NOW);
  const web = [
    { id: 'f00000000001', kind: 'news', delivered_at: '2026-12-15T05:20:00Z', mood: 'info', summary: '新闻已更新 39 条（AI 摘要暂不可用），最新：Here’s what happened in crypto today' },
    { id: 'r00000000001', kind: 'news', delivered_at: '2026-12-15T04:20:00Z', mood: 'bearish', summary: '新闻摘要：此前真实判断，整体偏空。' },
    { id: 'f00000000002', kind: 'news', delivered_at: '2026-12-15T03:20:00Z', mood: 'info', summary: '新闻已更新 38 条（AI 摘要暂不可用），最新：Ethereum Reserves on Binance Jump' },
  ];
  const html = grokDrawerMarkup({ ...base, web }, [], NOW).split('data-section="news"')[1].split('</section>')[0];
  assert.doesNotMatch(html, /AI 摘要暂不可用/);
  assert.match(html, /此前真实判断，整体偏空/);
  assert.match(html, /此前的判断/);
});
