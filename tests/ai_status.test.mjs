// AI 节点状态 panel (assets/live.mjs aiNodes / aiStatusMarkup): pure render from snapshot.ai_status.
import test from 'node:test';
import assert from 'node:assert/strict';
import { aiNodes, aiStatusMarkup } from '../assets/live.mjs';
import { grokDeliveries, grokMascot, grokToAnnounce } from '../assets/live.mjs';
import { grokTabMarkup } from '../assets/mascot.mjs';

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

test('mascot Grok tab lists recent outputs readable, newest first, escaped', () => {
  const a = withHistory(); a.grok.history.push({ id: 'd4d4d4d4d4d4', kind: 'evolution', delivered_at: '2026-12-14T09:00:00Z', summary: '<b>日亏硬停 20% → 25%</b>' });
  const html = grokTabMarkup(grokMascot(snap(a), NOW));
  assert.match(html, /Grok 智能体 · 已接入/);
  const order = [...html.matchAll(/data-kind="(\w+)"/g)].map(m => m[1]);
  assert.deepEqual(order, ['latency', 'news', 'evolution']);
  assert.match(html, /开仓延迟实测/); assert.match(html, /偏空/); assert.match(html, /12\/14 16:41|12-14 16:41|16:41/);
  assert.match(html, /&lt;b&gt;日亏硬停/);
  assert.match(grokTabMarkup(null), /等待 Grok 交付数据/);
});
