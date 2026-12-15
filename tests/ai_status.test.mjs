// AI 节点状态 panel (assets/live.mjs aiNodes / aiStatusMarkup): pure render from snapshot.ai_status.
import test from 'node:test';
import assert from 'node:assert/strict';
import { aiNodes, aiStatusMarkup } from '../assets/live.mjs';
import { grokDeliveries, grokMascot, grokToAnnounce } from '../assets/live.mjs';
import { grokDrawerMarkup, aiNodeRowMarkup, DRAWER_SECTIONS, addPin, removePin, movePin, pinTextFor } from '../assets/mascot.mjs';
import { readFileSync } from 'node:fs';

const NOW = Date.parse('2026-12-14T10:00:00Z');
const snap = (ai) => ({ trading_mode: 'live', updated_at: '2026-12-14T09:59:00Z', equity: 100, positions: [], ai_status: ai });
const good = () => ({
  checked_at: '2026-12-14T09:55:00Z',
  deepseek: { ok: true, key_ok: true, key_http: 200, key_latency_s: 0.42, limit: 20, limit_remaining: 17.25, usage: 2.75,
    last_call_at: '2026-12-14T09:00:00Z', line: '最近审批：拒绝 ETH 多 · 信心 60' },
  grok: { ok: true, summary: '最新新闻情绪：中性', web_ok: true, last_delivery_at: '2026-12-14T08:00:00Z', checked_at: '2026-12-14T08:00:00Z' },
});

test('no ai_status shows a muted waiting line instead of breaking', () => {
  for (const s of [null, snap(undefined), snap({}), snap('x')]) {
    assert.deepEqual(aiNodes(s, NOW), []);
    assert.match(aiStatusMarkup(s, NOW), /等待 AI 节点数据/);
  }
});

test('two green nodes with text labels, UTC+7 times and latency', () => {
  const nodes = aiNodes(snap(good()), NOW);
  assert.deepEqual(nodes.map(n => [n.id, n.ok]), [['deepseek', true], ['grok', true]]);
  const html = aiStatusMarkup(snap(good()), NOW);
  assert.equal((html.match(/data-state="ok"/g) || []).length, 2);
  assert.equal((html.match(/>正常</g) || []).length, 2);                    // not colour only
  assert.match(html, /最近审批：拒绝 ETH 多 · 信心 60/);
  assert.match(html, /接口延迟 0\.42 秒/);
  assert.match(html, /剩余额度 \$17\.25 \/ \$20\.00/);
  assert.match(html, /检查 12\/14 16:55/);                                   // 09:55Z = 16:55 UTC+7
  assert.match(html, /最新新闻情绪：中性/);
});

test('call latency is preferred over the key check latency', () => {
  const ai = good(); ai.deepseek.call_latency_s = 3.5;
  assert.match(aiStatusMarkup(snap(ai), NOW), /调用延迟 3\.50 秒/);
});

test('red DeepSeek: invalid key, call error, stale check', () => {
  const bad = good(); Object.assign(bad.deepseek, { ok: false, key_ok: false, key_http: 401, reason: '密钥检查失败：HTTP 401' });
  const [d] = aiNodes(snap(bad), NOW);
  assert.equal(d.ok, false);
  const html = aiStatusMarkup(snap(bad), NOW);
  assert.match(html, /data-node="deepseek" data-state="bad"/);
  assert.match(html, />异常</);
  assert.match(html, /密钥无效（HTTP 401）/);
  const stale = good(); stale.checked_at = '2026-12-14T06:00:00Z';
  assert.equal(aiNodes(snap(stale), NOW)[0].ok, false);
  assert.match(aiNodes(snap(stale), NOW)[0].reason, /3 小时/);
  const none = good(); delete none.deepseek.line;
  assert.equal(aiNodes(snap(none), NOW)[0].line, '暂无调用');
});

test('red Grok: old delivery or web check failed, even if the file said ok', () => {
  const old = good(); old.grok.last_delivery_at = '2026-12-13T09:00:00Z';
  assert.equal(aiNodes(snap(old), NOW)[1].ok, false);
  assert.match(aiNodes(snap(old), NOW)[1].reason, /24 小时/);
  const web = good(); web.grok.web_ok = false;
  assert.match(aiNodes(snap(web), NOW)[1].reason, /联网/);
  const missing = { checked_at: '2026-12-14T09:55:00Z', grok: { ok: false, reason: '暂无心跳（grok_status.json 不存在）' } };
  const nodes = aiNodes(snap(missing), NOW);
  assert.deepEqual(nodes.map(n => n.id), ['grok']);
  assert.match(aiStatusMarkup(snap(missing), NOW), /暂无心跳/);
});

test('text from the data files is escaped', () => {
  const ai = good(); ai.deepseek.line = '<img src=x onerror=alert(1)>'; ai.grok.summary = '"&\'';
  const html = aiStatusMarkup(snap(ai), NOW);
  assert.ok(!html.includes('<img'));
  assert.match(html, /&lt;img/);
  assert.match(html, /&quot;&amp;&#39;/);
});


const withHistory = () => { const a = good(); a.grok = { ...a.grok, last_delivery_at: '2026-12-14T09:41:00Z', kind: 'latency', mood: 'info', id: 'c3c3c3c3c3c3',
  summary: '开仓延迟实测：中位 3.7 秒', evolution: { last_reviewed_at: '2026-12-14T09:33:38Z', last_reviewed_by: 'grok', pending_proposals: 0 },
  history: [
    { id: 'a1a1a1a1a1a1', kind: 'news', delivered_at: '2026-12-14T09:32:00Z', summary: '最新新闻情绪：偏空（ETH 24h -6.7%）', mood: 'bearish' },
    { id: 'c3c3c3c3c3c3', kind: 'latency', delivered_at: '2026-12-14T09:41:00Z', summary: '开仓延迟实测：中位 3.7 秒', mood: 'info' },
    { id: 'bad', kind: 'news', delivered_at: 'nope', summary: 'x' },
  ] }; return a; };

test('Grok node reads as the connected agent with its latest delivery, type and UTC+7 time', () => {
  const [ds, g] = aiNodes(snap(withHistory()), NOW);
  assert.equal(ds.role, '快速开仓审批节点 · OpenRouter');
  assert.equal(g.name, 'Grok 智能体 · 已接入');
  assert.match(g.role, /新闻情绪分析 · 信号复核 · 策略进化复盘 \/ 提案/);
  assert.equal(g.line, '开仓延迟实测 · 16:41：开仓延迟实测：中位 3.7 秒');
  assert.ok(g.ok);
  assert.ok(g.meta.includes('心跳 = 实际分析交付'));
  assert.ok(g.meta.some(m => /策略进化复盘 .*16:33 · 待定提案 0/.test(m)));
  const html = aiStatusMarkup(snap(withHistory()), NOW);
  assert.match(html, /Grok 智能体 · 已接入/);
  assert.equal((html.match(/data-state="ok"/g) || []).length, 2);
});

test('deliveries newest first, invalid rows dropped; old snapshots fall back to the single summary', () => {
  assert.deepEqual(grokDeliveries(snap(withHistory())).map(d => d.id), ['c3c3c3c3c3c3', 'a1a1a1a1a1a1']);
  const old = grokDeliveries(snap(good()));
  assert.equal(old.length, 1);
  assert.equal(old[0].summary, '最新新闻情绪：中性');
});

test('mascot: chip shows Grok status + last delivery time, bubble shows each delivery once with a mood face', () => {
  const info = grokMascot(snap(withHistory()), NOW);
  assert.equal(info.chip.text, 'Grok ● 16:41');
  assert.ok(info.chip.ok);
  assert.match(info.chip.title, /最近交付 16:41（UTC\+7）/);
  assert.equal(info.latest.text, 'Grok · 开仓延迟实测 · 16:41：开仓延迟实测：中位 3.7 秒');
  assert.equal(info.latest.mood, 'report');
  assert.equal(grokToAnnounce(info, null).id, 'c3c3c3c3c3c3');
  assert.equal(grokToAnnounce(info, 'c3c3c3c3c3c3'), null);               // already seen: not repeated on refresh
  const bear = withHistory(); bear.grok.history = bear.grok.history.slice(0, 1);
  assert.equal(grokMascot(snap(bear), NOW).latest.mood, 'worried');      // bearish news → worried face
  const stale = grokMascot(snap(withHistory()), NOW + 25 * 3600000);
  assert.equal(stale.chip.text, 'Grok ○ 16:41');
  assert.equal(stale.ok, false);
  assert.equal(grokMascot(snap(undefined), NOW), null);
});

test('mascot drawer has exactly three Grok sections (联网分析 merged into 今日新闻摘要) and no trade / P&L content', () => {
  const a = withHistory();
  a.grok.history[0].points = ['ETH 24h -6.7%', '多单爆仓为主'];
  a.grok.pins = [{ id: 'e5e5e5e5e5e5', at: '2026-12-14T09:45:00Z', note: '盯 ETH 支撑' }, { id: 'f6f6f6f6f6f6', at: '2026-12-14T09:46:00Z', ref: 'a1a1a1a1a1a1' }];
  const info = grokMascot(snap(a), NOW);
  const html = grokDrawerMarkup(info, [], NOW);
  assert.deepEqual([...html.matchAll(/<section class="grok-card" data-section="(\w+)"/g)].map(m => m[1]), DRAWER_SECTIONS);
  assert.deepEqual(DRAWER_SECTIONS, ['news', 'heartbeat', 'pins']);
  assert.doesNotMatch(html, /联网分析<|data-section="web"/);
  for (const h of ['今日新闻摘要', '心跳检查', '我的置顶']) assert.match(html, new RegExp('<h3[^>]*>' + h + '</h3>'));
  assert.doesNotMatch(html, /权益|盈亏|持仓|USDT|成交|浮盈|浮亏|companion-tab|role="tab"/);
  // 1 news: today's latest news delivery with sentiment, time and key points
  const news = html.split('data-section="news"')[1].split('</section>')[0];
  assert.match(news, /最新新闻情绪：偏空/); assert.match(news, /偏空/); assert.match(news, /16:32/); assert.match(news, /<li>多单爆仓为主<\/li>/);
  // UG-116c: non-news deliveries (latency) stay reachable in a collapsed 其他 AI 交付 line at the bottom of 今日新闻摘要, still pinnable;
  // the news delivery is shown there as an earlier judgment (no feed in this fixture)
  const other = news.split('<details class="news-other"')[1];
  assert.ok(other, '其他 AI 交付 missing');
  assert.doesNotMatch(news, /<details class="news-other" open/);
  assert.match(news, /其他 AI 交付（1）/);
  assert.deepEqual([...other.matchAll(/data-kind="(\w+)"/g)].map(m => m[1]), ['latency']);
  assert.match(other, /data-pin="d:c3c3c3c3c3c3"/);
  assert.doesNotMatch(news, /class="news-earlier"/);   // the only news delivery is the current judgment itself → not repeated
  assert.equal((news.match(/最新新闻情绪：偏空（ETH 24h -6.7%）/g) || []).length, 1);
  // 3 heartbeat: Grok status, delivery / heartbeat time, web_ok, staleness
  const beat = html.split('data-section="heartbeat"')[1].split('</section>')[0];
  assert.match(beat, /data-state="ok"/); assert.match(beat, /最近交付 12\/14 16:41|最近交付 12-14 16:41/); assert.match(beat, /联网 正常/);
  assert.doesNotMatch(beat, /DeepSeek/);                                                   // DeepSeek moved to the node row at the top
  // 4 pins: Grok's server pins (note + resolved delivery) and a note form
  const pins = html.split('data-section="pins"')[1].split('</section>')[0];
  assert.equal((pins.match(/Grok 置顶/g) || []).length, 2);
  assert.match(pins, /盯 ETH 支撑/); assert.match(pins, /新闻情绪 · 16:32：最新新闻情绪：偏空/);
  assert.match(pins, /<form class="grok-note"/);
});

test('drawer empty states use only real data', () => {
  const html = grokDrawerMarkup(null, [], NOW);
  for (const t of ['暂无今日新闻摘要', '暂无 Grok 心跳数据', '还没有置顶']) assert.match(html, new RegExp(t));
  const old = withHistory();                                         // news exists but is from yesterday (UTC+7)
  old.grok.history[0].delivered_at = '2026-12-13T09:32:00Z';
  const h2 = grokDrawerMarkup(grokMascot(snap(old), NOW), [], NOW);
  assert.match(h2, /暂无今日新闻摘要（上一次：12\/13 16:32|暂无今日新闻摘要（上一次：12-13 16:32/);
  const red = grokMascot(snap(withHistory()), NOW + 25 * 3600000);
  const h3 = grokDrawerMarkup(red, [], NOW + 25 * 3600000);
  assert.match(h3, /grok-beat" data-state="bad"/); assert.match(h3, /超过 24 小时未交付（变红）/);
});

test('我的置顶: add (no duplicates), remove, reorder up / down, pin text kept from the item', () => {
  const info = grokMascot(snap(withHistory()), NOW);
  let pins = [];
  pins = addPin(pins, { id: 'd:c3c3c3c3c3c3', text: pinTextFor(info, 'd:c3c3c3c3c3c3') }, 1);
  pins = addPin(pins, { id: 'card:heartbeat', text: pinTextFor(info, 'card:heartbeat') }, 2);
  pins = addPin(pins, { id: 'note:1', text: '看 BTC 资金费率', note: true }, 3);
  pins = addPin(pins, { id: 'note:1', text: 'dup', note: true }, 4);
  assert.deepEqual(pins.map(p => p.id), ['note:1', 'card:heartbeat', 'd:c3c3c3c3c3c3']);
  assert.match(pins[2].text, /开仓延迟实测 · 12\/14 16:41|开仓延迟实测 · 12-14 16:41/);
  assert.match(pins[1].text, /Grok 心跳 正常/);
  assert.equal(pinTextFor(info, 'd:nope'), null);
  pins = movePin(pins, 'd:c3c3c3c3c3c3', -1);
  assert.deepEqual(pins.map(p => p.id), ['note:1', 'd:c3c3c3c3c3c3', 'card:heartbeat']);
  assert.equal(movePin(pins, 'note:1', -1), pins);                    // already first
  const html = grokDrawerMarkup(info, pins, NOW);
  assert.match(html, /data-up="note:1" aria-label="上移" disabled/);
  assert.match(html, /data-down="card:heartbeat" aria-label="下移" disabled/);
  assert.match(html, /📝 看 BTC 资金费率/);
  pins = removePin(pins, 'note:1');
  assert.deepEqual(pins.map(p => p.id), ['d:c3c3c3c3c3c3', 'card:heartbeat']);
});

test('mascot mood comes only from Grok: delivery sentiment, offline when the heartbeat is red', () => {
  const bear = withHistory(); bear.grok.history = bear.grok.history.slice(0, 1);
  assert.equal(grokMascot(snap(bear), NOW).face.state, 'worried');
  assert.equal(grokMascot(snap(withHistory()), NOW).face.state, 'report');
  const red = grokMascot(snap(withHistory()), NOW + 25 * 3600000);
  assert.equal(red.face.state, 'offline'); assert.match(red.face.message, /Grok 心跳异常/);
});

test('app wiring: no trade or P&L calls into the mascot; drawer is labelled as Grok', () => {
  const app = readFileSync(new URL('../assets/app.mjs', import.meta.url), 'utf8');
  for (const bad of ['mascot.burst', 'mascot.setWork', 'mascot.update(', 'mascot.setPipInfo', 'pnlComment', 'pnlMood', 'workState('])
    assert.ok(!app.includes(bad), bad);
  assert.match(app, /const notify = line => \{ toast\(line\.text\); \}/);
  assert.match(app, /mascot\.setGrok\(/); assert.match(app, /mascot\.announceGrok\(/);
  const m = readFileSync(new URL('../assets/mascot.mjs', import.meta.url), 'utf8');
  assert.match(m, /MODI 团队伙伴 · Grok/);
  assert.doesNotMatch(m, /companion-tab|renderStatus|renderFeed|burst\(/);
});

test('Grok drawer: AI node row (Grok + DeepSeek chips) sits above the four cards; tap expands the full node details', () => {
  const s0 = snap(withHistory());
  const info = { ...grokMascot(s0, NOW), nodes: aiNodes(s0, NOW) };
  const html = grokDrawerMarkup(info, [], NOW);
  const row = html.indexOf('class="grok-nodes"'), first = html.indexOf('data-section="news"');
  assert.ok(row >= 0 && row < first);
  assert.deepEqual([...html.matchAll(/<details class="grok-node" data-node="(\w+)" data-state="(\w+)"/g)].map(m => [m[1], m[2]]), [['grok', 'ok'], ['deepseek', 'ok']]);
  assert.match(html, /<b>Grok<\/b><span class="grok-node-state">正常/);
  assert.match(html, /<b>DeepSeek<\/b><span class="grok-node-state">正常/);
  assert.match(html, /Grok 智能体 · 已接入/);
  assert.match(html, /快速开仓审批节点 · OpenRouter/);
  assert.match(html, /心跳 = 实际分析交付/);
  assert.match(html, /最近交付 \d\d\/\d\d \d\d:\d\d/);
  assert.doesNotMatch(html, /<details class="grok-node"[^>]* open>/);
  assert.match(grokDrawerMarkup(info, [], NOW, ['deepseek']), /data-node="deepseek" data-state="ok" open>/);
  assert.deepEqual([...html.matchAll(/<section class="grok-card" data-section="(\w+)"/g)].map(m => m[1]), DRAWER_SECTIONS);
  const bad = good(); Object.assign(bad.deepseek, { ok: false, reason: '<b>坏了</b>' });
  const red = grokDrawerMarkup({ nodes: aiNodes(snap(bad), NOW) }, [], NOW);
  assert.match(red, /data-node="deepseek" data-state="bad"/);
  assert.match(red, /&lt;b&gt;坏了/); assert.doesNotMatch(red, /<b>坏了/);
  assert.match(grokDrawerMarkup(null, [], NOW), /AI 节点状态：等待数据/);
  assert.match(aiNodeRowMarkup([], []), /等待数据/);
});

test('实时盯盘 node from /rt.json (snapshot.rt_watch): shadow count, last event, stale and missing are harmless', () => {
  const rt = { updated_at: '2026-12-14T09:59:30Z', mode: 'shadow', count_day: 'utc', day: '2026-12-14', would_trigger_today: 3,
    suppressed_today: 2, prices_ok: true, summary_ok: true, stale: null, program_positions: 2,
    last_event: { ts: '2026-12-14T09:40:00Z', type: 'near_stop', inst: 'SUI-USDT-SWAP', target: 'trader', would_trigger: true, suppressed: null } };
  const nodes = aiNodes({ ...snap(good()), rt_watch: rt }, NOW);
  assert.deepEqual(nodes.map(n => n.id), ['deepseek', 'grok', 'rt']);
  const n = nodes[2];
  assert.equal(n.ok, true); assert.match(n.name, /影子模式/);
  assert.match(n.line, /今日（UTC）本应触发 3 次 · 受限 2 次/);
  assert.match(n.meta[0], /接近止损 SUI .*本应触发/);
  // only the watcher, no AI status yet
  assert.deepEqual(aiNodes({ ...snap(undefined), rt_watch: rt }, NOW).map(n => n.id), ['rt']);
  // suppressed last event, stale heartbeat, bad prices
  const sup = rtNodeOf({ ...rt, last_event: { ...rt.last_event, would_trigger: false, suppressed: 'signal_window' } });
  assert.match(sup.meta[0], /未触发：信号窗口内/);
  assert.match(rtNodeOf({ ...rt, updated_at: '2026-12-14T09:50:00Z' }).reason, /没有心跳/);
  assert.match(rtNodeOf({ ...rt, prices_ok: false }).reason, /行情/);
  for (const bad of [null, 'x', {}, { ...rt, mode: 'evil' }, { error: 'no rt' }]) assert.deepEqual(aiNodes({ ...snap(undefined), rt_watch: bad }, NOW), []);
  const row = aiNodeRowMarkup(nodes, []);
  assert.match(row, /data-node="rt" data-state="ok"/); assert.match(row, /<b>盯盘<\/b>/);
  function rtNodeOf(r) { return aiNodes({ ...snap(undefined), rt_watch: r }, NOW)[0]; }
});
