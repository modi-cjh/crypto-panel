// OKX live account (real money). Two sources with the same fields:
//   1. the server's read-only API (tools/live_readapi.py behind Caddy): /live.json = {snapshot, fills, trades}, refreshed every minute
//   2. the live-data branch, published hourly by tools/live_sync.py (fallback when the API cannot be reached):
//   snapshot.json  equity / available / day PnL / paused / halted / positions with stop and target
//   fills.json     recent opens / closes and a short list of skips / pauses
//   trades.json    closed trades (entry / exit / PnL / hold time / exit type / seed) and statistics (optional, newer syncs)
// Pure functions only (rendering to HTML strings); the page wiring lives in app.mjs.
import { coinIcon } from './coins.mjs';

export const LIVE_BASE = 'https://raw.githubusercontent.com/modi-cjh/crypto-panel/live-data/';
export const LIVE_SNAPSHOT_URL = LIVE_BASE + 'snapshot.json';
export const LIVE_FILLS_URL = LIVE_BASE + 'fills.json';
// Server read-only API (GET only, whitelisted fields, no keys). tickers.json = OKX public tickers cached by the server,
// the market fallback when the browser cannot reach OKX directly (some 4G networks block it).
export const LIVE_API_BASE = 'https://139-180-146-42.sslip.io/';
export const LIVE_API_URL = LIVE_API_BASE + 'live.json';
export const LIVE_TICKERS_URL = LIVE_API_BASE + 'tickers.json';
// Server push (SSE): public mark prices of the open positions about once a second; the account base still comes from /live.json.
export const LIVE_STREAM_URL = LIVE_API_BASE + 'stream';
export const API_FRESH = 5 * 60000;    // an API document older than this is no better than live-data: say so
// The trader runs hourly on the server and the box syncs hourly; raw.githubusercontent caches ~5 minutes.
export const LIVE_STALE = 2.5 * 3600000;
export const LIVE_COLOR = '#06727d';
const MARK_FRESH = 30000;

const finite = Number.isFinite;
const num = v => v === null || v === undefined || v === '' ? NaN : Number(v);
const isInst = s => typeof s === 'string' && /^[A-Z0-9]+-USDT-SWAP$/.test(s);
const stamp = t => typeof t === 'string' && finite(Date.parse(t));
export const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const fmt = (v, d = 2) => finite(v) ? v.toLocaleString('zh-CN', { minimumFractionDigits: d, maximumFractionDigits: d }) : '—';
export const signed = (v, d = 2) => finite(v) ? (v > 0 ? '+' : '') + fmt(v, d) : '—';
export const tone = v => finite(v) ? v >= 0 ? 'up' : 'down' : '';
const clock = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Phnom_Penh', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
export const time = t => { const ms = typeof t === 'number' ? t : Date.parse(t); return finite(ms) ? clock.format(ms) : '—'; };
// Prices at exchange precision: about five significant digits, no padding zeros.
export const px = v => finite(v) ? v.toLocaleString('zh-CN', { minimumFractionDigits: 0, maximumFractionDigits: Math.min(8, Math.max(2, 4 - Math.floor(Math.log10(Math.abs(v) || 1)))) }) : '—';
const coin = inst => String(inst ?? '').split('-')[0];
const sideNum = s => s === 'long' || s === 1 ? 1 : s === 'short' || s === -1 ? -1 : 0;

export function validLiveSnapshot(d) {
  return d !== null && typeof d === 'object' && d.trading_mode === 'live' && stamp(d.updated_at) && finite(d.equity) &&
    Array.isArray(d.positions) && d.positions.every(p => p && isInst(p.inst) && sideNum(p.side) !== 0) &&
    (d.history === undefined || Array.isArray(d.history) && d.history.every(p => Array.isArray(p) && finite(p[0]) && finite(p[1])));
}
export function validLiveFills(d) {
  const row = r => r && typeof r === 'object' && stamp(r.ts) && typeof r.action === 'string';
  return d !== null && typeof d === 'object' && Array.isArray(d.fills) && d.fills.every(row) && (d.events === undefined || Array.isArray(d.events) && d.events.every(row));
}

// Floating PnL from fresh public mark prices (marks: Map inst -> {price, at}); otherwise the synced values.
export function liveView(d, marks = new Map(), now = Date.now()) {
  if (!d) return null;
  const positions = d.positions.map(p => {
    const side = sideNum(p.side), m = marks.get(p.inst), mark = m && now - m.at >= 0 && now - m.at <= MARK_FRESH ? m.price : 0;
    const qty = Math.abs(num(p.contracts)), ct = num(p.ctVal) > 0 ? num(p.ctVal) : NaN, entry = num(p.avgPx);
    if (mark > 0 && ct > 0 && qty > 0 && entry > 0) return { ...p, side, mark, upl: side * qty * ct * (mark - entry), live: true };
    return { ...p, side, mark: num(p.markPx), upl: num(p.upl), live: false };
  });
  const recorded = d.positions.reduce((s, p) => s + (finite(num(p.upl)) ? num(p.upl) : 0), 0);
  const live = positions.length > 0 && positions.every(p => p.live);
  const equity = live ? d.equity - recorded + positions.reduce((s, p) => s + p.upl, 0) : d.equity;
  const dayStart = num(d.day_start), start = num(d.start_equity);
  const day = dayStart > 0 ? equity - dayStart : dayStart === 0 ? equity : null;   // day_start 0: baseline reset to 0
  return {
    equity, available: num(d.available), live, positions,
    day, dayPct: day === null || !(dayStart > 0) ? null : day / dayStart * 100,
    total: start > 0 ? equity - start : start === 0 ? equity : null, totalPct: start > 0 ? (equity / start - 1) * 100 : null,
    upl: positions.reduce((s, p) => s + (finite(p.upl) ? p.upl : 0), 0),
    margin: positions.reduce((s, p) => s + (finite(num(p.margin)) ? num(p.margin) : 0), 0),
  };
}

export function liveFreshness(d, now = Date.now()) {
  if (!d) return { text: '等待实盘快照', stale: true, minutes: null };
  const age = Math.max(0, now - Date.parse(d.updated_at)), mins = Math.floor(age / 60000);
  const ago = mins < 1 ? '刚刚' : mins < 90 ? `${mins} 分钟前` : `${Math.round(mins / 60)} 小时前`;
  const stale = age > LIVE_STALE;
  return { text: `更新 ${time(d.updated_at)}（金边时间 UTC+7）· ${ago}${stale ? ' · 超过 2.5 小时未更新，可能离线' : ''}`, stale, minutes: mins };
}

export function liveStatus(d, now = Date.now()) {
  if (!d) return { label: '等待数据', cls: 'muted' };
  if (now - Date.parse(d.updated_at) > LIVE_STALE) return { label: '数据离线', cls: 'down' };
  if (d.halted) return { label: '日亏停手', cls: 'down' };
  if (d.paused) return { label: '已暂停', cls: 'muted' };
  if (d.dry_run) return { label: '空跑 · 不下单', cls: 'muted' };
  return { label: '实盘运行中', cls: 'up' };
}

export function liveCurveSVG(d) {
  const pts = (d?.history || []).slice().sort((a, b) => a[0] - b[0]);
  if (pts.length < 2 || pts.at(-1)[0] === pts[0][0]) return '<p class="empty">资金曲线会在实盘运行几个小时后出现（每次运行一个点）</p>';
  const base = num(d.start_equity) > 0 || num(d.start_equity) === 0 ? num(d.start_equity) : pts[0][1], t0 = pts[0][0], t1 = pts.at(-1)[0], vals = pts.map(p => p[1]);
  const lo = Math.min(...vals, base), hi = Math.max(...vals, base), pad = Math.max((hi - lo) * .12, base * .002);
  const W = 680, H = 250, L = 118, R = 14, T = 18, B = 44, x = t => L + (t - t0) / (t1 - t0) * (W - L - R), y = v => T + (hi + pad - v) / (hi - lo + pad * 2) * (H - T - B);
  const grid = [hi + pad, base, lo - pad].map(v => `<line x1="${L}" x2="${W - R}" y1="${y(v).toFixed(1)}" y2="${y(v).toFixed(1)}" class="${v === base ? 'sim-base' : 'equity-grid'}"/><text x="${L - 14}" y="${(y(v) + 4).toFixed(1)}" text-anchor="end">${fmt(v)}</text>`).join('');
  const dir = vals.at(-1) >= vals[0] ? 'curve-up' : 'curve-down', line = pts.map(p => `${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join(' ');
  const floor = (H - B).toFixed(1), tip = `<circle class="curve-tip ${dir}" cx="${x(t1).toFixed(1)}" cy="${y(vals.at(-1)).toFixed(1)}" r="4.5"/>`;
  const grad = `<defs><linearGradient id="live-curve-grad" class="curve-grad ${dir}" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-opacity=".24"/><stop offset="1" stop-opacity="0"/></linearGradient></defs>`;
  return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="OKX 实盘账户资金曲线">${grad}${grid}<polygon class="curve-area ${dir}" fill="url(#live-curve-grad)" points="${x(t0).toFixed(1)},${floor} ${line} ${x(t1).toFixed(1)},${floor}"/>` +
    `<polyline class="curve-line ${dir}" points="${line}" fill="none" stroke="${LIVE_COLOR}" stroke-width="2" vector-effect="non-scaling-stroke"/>${tip}` +
    `<text x="${L}" y="${H - 8}">${time(t0)}</text><text x="${W - R}" y="${H - 8}" text-anchor="end">${time(t1)}</text></svg>`;
}

const MODES = { cross: '全仓', isolated: '逐仓' };
const STRATEGIES = { evolved: '进化冠军' };
// One row per position: coin, side, leverage and floating PnL visible; tap for the details.
export function livePositionsMarkup(d, view, { open = false } = {}) {
  if (!d || !view) return '<p class="skeleton" role="status">数据加载中</p>';
  if (!view.positions.length) return '<p class="empty">当前没有持仓，等待策略信号</p>';
  return view.positions.map(p => {
    const margin = num(p.margin), pct = margin > 0 && finite(p.upl) ? p.upl / margin * 100 : null;
    const tag = !p.ours ? '人工仓位（程序不管理）' : p.champion ? `${esc(p.champion)}${p.leader ? ' · <b>第一名</b>' : ''}` : esc(STRATEGIES[p.strategy] || '策略仓位');
    // One dense line under the seed: entry · stop · target (shown on phones, where the details take a tap).
    const line = [['入', num(p.avgPx), ''], ['损', num(p.stop), 'down'], ['盈', num(p.target), 'up']].filter(([, v]) => finite(v))
      .map(([k, v, c]) => `<span class="${c}">${k} ${px(v)}</span>`).join(' · ');
    const cells = [
      ['张数', finite(num(p.contracts)) ? esc(Math.abs(num(p.contracts))) : '—'],
      ['杠杆 / 模式', `${esc(finite(num(p.lever)) ? num(p.lever) : '—')}× · ${esc(MODES[p.mgnMode] || p.mgnMode || '—')}`],
      ['开仓均价', px(num(p.avgPx))],
      [p.live ? '标记价（实时）' : `标记价（${time(d.updated_at)}）`, px(p.mark)],
      ['止损', finite(num(p.stop)) ? `<span class="down">${px(num(p.stop))}</span>` : '—'],
      ['止盈', finite(num(p.target)) ? `<span class="up">${px(num(p.target))}</span>` : '—'],
      ['保证金 USDT', fmt(margin)],
      ['浮盈 USDT', finite(p.upl) ? signed(p.upl, 4) : '—', tone(p.upl)],
      ['收益率（按保证金）', pct === null ? '—' : `${signed(pct)}%`, tone(p.upl)],
    ];
    return `<details class="okx-pos sim-position${p.ours ? '' : ' manual'}" data-inst="${esc(p.inst)}"${open ? ' open' : ''}><summary>` +
      `<span class="okx-pos-coin">${coinIcon(p.inst)}<b>${esc(coin(p.inst))}</b><i class="okx-side ${p.side === 1 ? 'up' : 'down'}">${p.side === 1 ? '多' : '空'} ${esc(finite(num(p.lever)) ? num(p.lever) : '—')}×</i></span>` +
      `<span class="okx-pos-tag"><span>${tag}</span><small class="okx-pos-line">${line}</small></span>` +
      `<span class="okx-pos-pnl ${tone(p.upl)}"><b>${finite(p.upl) ? `${signed(p.upl)} USDT` : '—'}</b><small>${pct === null ? '' : `${signed(pct)}%`}</small></span>` +
      `<button type="button" class="okx-pos-chart" data-chart-inst="${esc(p.inst)}" aria-label="${esc(coin(p.inst))} K 线（入场 / 止损 / 止盈）" title="看 K 线"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 3v3H4v9h2v6h2v-6h2V6H8V3zm10 2v4h-2v8h2v4h2v-4h2V9h-2V5z"/></svg></button></summary>` +
      `<div class="history-metrics okx-pos-body">${cells.map(([k, v, c = '']) => `<div><span>${k}</span><strong class="${c}">${v}</strong></div>`).join('')}</div></details>`;
  }).join('');
}

const ACTIONS = { open: '开仓', close: '平仓', closed_on_exchange: '交易所止损 / 止盈触发', amend_stop: '上移止损', restore_stop: '补挂止损', restore_target: '补挂止盈', amend_target: '调整止盈',
  daily_halt: '日亏停手', flatten: '全部平仓并暂停', skip: '跳过信号', pause: '暂停开仓', resume: '恢复开仓', error: '出错' };
const OUTCOME = { stop: '交易所止损触发', target: '交易所止盈触发', liquidation: '强平' };
const REASONS = { paper_entry_too_old: '信号太旧，价格已离开入场区间', stop_too_close_or_crossed: '价格已接近或越过止损', target_already_reached: '价格已到止盈',
  size_below_minimum: '仓位小于最小下单量', insufficient_margin: '保证金不足', exchange_position_exists_not_ours: '交易所已有人工仓位', no_price: '取不到价格',
  no_instrument_spec: '取不到合约信息', no_leverage_spec: '取不到杠杆上限', same_side_risk: '达到同向风险上限', same_side_count: '同方向持仓数已达上限',
  existing_risk_unknown: '现有仓位风险暂时无法确认', stop_before_liquidation: '止损前会触及强平线', paper_closed: '策略信号平仓', reverse_signal: '反向信号平仓', trailing_stop: '移动止损平仓', manual_user: '手动平仓', take_profit: '止盈平仓', stop_loss: '止损平仓', daily_halt: '日亏停手平仓',
  manual_flatten: '手动全部平仓', stop_missing_price_beyond_stop: '止损单缺失且价格已越过止损', signals_stale: '信号过期' };
const titleOf = a => a.action === 'closed_on_exchange' && OUTCOME[a.outcome] ? OUTCOME[a.outcome] : ACTIONS[a.action] || a.action;
const toneOf = a => (a.action === 'close' || a.action === 'closed_on_exchange') && finite(num(a.pnl)) ? (num(a.pnl) >= 0 ? 'close' : 'stop')
  : { open: 'open', close: 'close', closed_on_exchange: 'stop', daily_halt: 'stop', error: 'stop', flatten: 'stop' }[a.action] || 'info';
export function fillDetail(a) {
  const side = sideNum(a.side) === 1 ? '多' : sideNum(a.side) === -1 ? '空' : '';
  const parts = [];
  if (a.action === 'open') parts.push(`${side} ${a.contracts ?? '—'} 张 @ ${px(num(a.price))}`, finite(num(a.stop)) ? `止损 ${px(num(a.stop))}` : '', finite(num(a.target)) ? `止盈 ${px(num(a.target))}` : '', finite(num(a.leverage)) ? `${num(a.leverage)}×` : '');
  else if (a.action === 'skip' || a.action === 'close') parts.push(REASONS[a.reason] || a.reason || '');
  if (a.action === 'close' || a.action === 'closed_on_exchange') parts.push(finite(num(a.close_price)) ? `成交价 ${px(num(a.close_price))}` : '', finite(num(a.pnl)) ? `已实现 ${signed(num(a.pnl))} USDT（含手续费）` : '');
  if (a.action === 'amend_stop' || a.action === 'restore_stop') parts.push(finite(num(a.stop)) ? `止损 ${px(num(a.stop))}` : '');
  return parts.filter(Boolean).join(' · ');
}
export function liveFillsMarkup(rows, limit = 15, empty = '还没有成交，等待策略信号') {
  const list = (rows || []).slice(0, limit);
  if (!list.length) return `<li class="empty">${esc(empty)}</li>`;
  return list.map(a => { const detail = fillDetail(a);
    return `<li class="okx-act" data-tone="${toneOf(a)}"><div><span><i class="okx-act-dot" aria-hidden="true"></i><b>${esc(titleOf(a))}${isInst(a.inst) ? ' · ' + esc(coin(a.inst)) : ''}</b>${a.dry_run ? ' <small class="muted">(空跑)</small>' : ''}</span><time>${esc(time(a.ts))}</time></div>${detail ? `<p>${esc(detail)}</p>` : ''}</li>`;
  }).join('');
}

// ---- companion (mascot) -------------------------------------------------------------------------
const fillKey = a => `${a.ts}|${a.action}|${a.inst}`;
// Fills that appeared since the previous fills.json, oldest first, shaped for robot-work.tradeBurst.
export function liveNewFills(prev, next) {
  if (!prev || !next) return [];
  const seen = new Set((prev.fills || []).map(fillKey));
  return (next.fills || []).filter(a => !seen.has(fillKey(a))).reverse().map(a => ({ ...a, side: sideNum(a.side) }));
}
export function liveFeed(fills, limit = 20) {
  return (fills?.fills || []).map(a => ({ ts: Date.parse(a.ts), text: `${titleOf(a)}${isInst(a.inst) ? ' ' + coin(a.inst) : ''}${fillDetail(a) ? ' · ' + fillDetail(a) : ''}`,
    mood: toneOf(a) === 'stop' ? 'sad' : 'event' })).filter(r => finite(r.ts)).slice(0, limit);
}
export function liveMascotState(d, fills, now = Date.now()) {
  if (!d || now - Date.parse(d.updated_at) > LIVE_STALE) return { state: 'offline', label: '离线', message: '实盘账户超过 2.5 小时没有更新，我在等下一次同步' };
  if (d.halted) return { state: 'paused', label: '停手', message: '今日触发日亏停手，不再开新仓' };
  if (d.paused) return { state: 'paused', label: '暂停', message: '实盘已暂停开新仓' };
  const latest = (fills?.fills || []).find(a => ['open', 'close', 'closed_on_exchange'].includes(a.action) && now - Date.parse(a.ts) >= 0 && now - Date.parse(a.ts) <= 3 * 3600000);
  if (latest?.action === 'open') return { state: 'excited', label: '刚开仓', message: `刚开仓 ${coin(latest.inst)} ${sideNum(latest.side) === 1 ? '多' : '空'}` };
  if (latest) return { state: finite(num(latest.pnl)) && num(latest.pnl) >= 0 ? 'happy' : 'sad', label: '刚平仓', message: `${coin(latest.inst)} ${titleOf(latest)}` };
  const v = liveView(d, new Map(), now);
  if (v.day > 0) return { state: 'happy', label: '今日盈利', message: `实盘今日 ${signed(v.day)} USDT` };
  return { state: 'idle', label: '待命', message: d.positions.length ? `实盘持仓 ${d.positions.length} 个，止损挂在交易所` : '实盘空仓中，等待新信号' };
}

// ---- status light (header): normal / paused / halted / stale ------------------------------------
// Stale after 2 hours without a new snapshot (the trader runs and the box syncs hourly).
export const LIGHT_STALE = 2 * 3600000;
export function liveLight(d, now = Date.now()) {
  if (!d || !stamp(d.updated_at)) return { state: 'wait', label: '等待数据', title: '正在读取实盘快照' };
  const age = now - Date.parse(d.updated_at), hrs = Math.floor(age / 3600000), mins = Math.max(0, Math.floor(age / 60000));
  const ago = mins < 90 ? `${mins} 分钟前` : `${hrs} 小时前`;
  if (age > LIGHT_STALE) return { state: 'stale', label: '数据过期', title: `超过 2 小时没有更新（最近 ${time(d.updated_at)}，${ago}）` };
  if (d.halted) return { state: 'halted', label: '熔断', title: `当日亏损触发熔断，今天不再开新仓 · 更新 ${ago}` };
  if (d.paused) return { state: 'paused', label: '暂停', title: `实盘已暂停开新仓 · 更新 ${ago}` };
  if (d.dry_run) return { state: 'paused', label: '空跑', title: `空跑模式，不会真实下单 · 更新 ${ago}` };
  return { state: 'ok', label: '运行正常', title: `实盘运行中 · 更新 ${ago}` };
}
export function liveLightMarkup(d, now = Date.now()) {
  const l = liveLight(d, now);
  return `<i class="live-light-dot" aria-hidden="true"></i><b>${esc(l.label)}</b>`;
}

// ---- closed trades + statistics (live-data/trades.json, built box-side by live_sync.build_trades) ----
export const LIVE_TRADES_URL = LIVE_BASE + 'trades.json';
export function validLiveTrades(d) {
  return d !== null && typeof d === 'object' && Array.isArray(d.trades) &&
    d.trades.every(t => t && typeof t === 'object' && isInst(t.inst) && stamp(t.closed_at)) &&
    (d.stats === undefined || d.stats === null || typeof d.stats === 'object');
}
const EXIT = { tp: ['止盈', 'up'], sl: ['止损', 'down'], liq: ['强平', 'down'], other: ['策略平仓', 'muted'], unknown: ['交易所平仓', 'muted'] };
export function exitLabel(t) {
  const [label, cls] = EXIT[t?.exit_type] || EXIT.unknown;
  return { label: t?.exit_type === 'other' && REASONS[t.reason] ? REASONS[t.reason] : label, short: label, cls };
}
export function holdText(min) {
  if (!finite(min) || min < 0) return '—';
  if (min < 60) return `${Math.round(min)} 分钟`;
  if (min < 48 * 60) { const h = Math.floor(min / 60), m = Math.round(min % 60); return m ? `${h} 小时 ${m} 分` : `${h} 小时`; }
  const d = Math.floor(min / 1440), h = Math.round((min % 1440) / 60); return h ? `${d} 天 ${h} 小时` : `${d} 天`;
}
const seedOf = t => t.champion ? esc(t.champion) + (t.leader ? ' · <b>第一名</b>' : '') : esc(STRATEGIES[t.strategy] || t.strategy || '—');
// One row per closed trade (newest first). Tap a row to see its candles.
export function closedTradesMarkup(doc, { limit = 20 } = {}) {
  if (!doc) return '<p class="skeleton" role="status">数据加载中</p>';
  const list = doc.trades || [];
  if (!list.length) return '<p class="empty">还没有已平仓的交易。第一笔平仓（止盈 / 止损 / 策略平仓）后会出现在这里。</p>';
  const row = (t, i) => {
    const side = sideNum(t.side), ex = exitLabel(t), pnl = num(t.pnl), pct = num(t.roe_pct), move = num(t.pnl_pct);
    return `<li class="trade-row" data-trade="${i}" tabindex="0" role="button" aria-label="${esc(coin(t.inst))} 已平仓，查看 K 线">` +
      `<span class="trade-coin">${coinIcon(t.inst)}<b>${esc(coin(t.inst))}</b><i class="okx-side ${side === 1 ? 'up' : 'down'}">${side === 1 ? '多' : side === -1 ? '空' : '—'}${finite(num(t.leverage)) ? ' ' + esc(num(t.leverage)) + '×' : ''}</i></span>` +
      `<span class="trade-px"><small>入场 → 出场</small>${px(num(t.entry))} → ${px(num(t.exit))}</span>` +
      `<span class="trade-pnl ${tone(pnl)}"><b>${finite(pnl) ? signed(pnl) + ' U' : '—'}</b><small>${finite(pct) ? signed(pct) + '%' : finite(move) ? signed(move) + '%' : ''}</small></span>` +
      `<span class="trade-meta"><i class="trade-exit ${ex.cls}" title="${esc(ex.label)}">${esc(ex.short)}</i><span>${esc(holdText(num(t.hold_minutes)))}</span><span class="trade-seed">${seedOf(t)}</span><time>${esc(time(t.closed_at))}</time></span></li>`;
  };
  const head = list.slice(0, limit).map(row).join(''), rest = list.slice(limit);
  return `<ol class="trade-list">${head}</ol>` + (rest.length ? `<details class="trade-more"><summary>更早的 ${rest.length} 笔</summary><ol class="trade-list">${rest.map((t, i) => row(t, i + limit)).join('')}</ol></details>` : '') +
    '<p class="trade-note muted">盈亏 USDT 为交易所已实现盈亏（含手续费与资金费）；% 为按杠杆计的保证金收益率（不含费用）。点一行看 K 线。</p>';
}

// Max drawdown of an equity curve [[ms, equity], ...] (fallback when trades.json has no stats yet).
export function curveDrawdown(history) {
  let peak = null, best = { usdt: 0, pct: 0 };
  for (const [, e] of (history || []).slice().sort((a, b) => a[0] - b[0])) {
    if (!finite(e)) continue;
    if (peak === null || e > peak) peak = e;
    else if (peak > 0 && (peak - e) / peak * 100 > best.pct) best = { usdt: peak - e, pct: (peak - e) / peak * 100 };
  }
  return peak === null ? null : best;
}
const ratio = v => finite(v) ? fmt(v, 2) : '—';
export function tradeStatsMarkup(doc, snapshot) {
  if (!doc && !snapshot) return '<p class="skeleton" role="status">数据加载中</p>';
  const s = doc?.stats || {}, o = s.overall || {}, dd = s.equity_drawdown || curveDrawdown(snapshot?.history);
  const n = finite(o.trades) ? o.trades : (doc?.trades || []).length;
  const cells = [
    ['已平仓', `${n} 笔`, '', finite(o.tp) || finite(o.sl) ? `止盈 ${o.tp ?? 0} · 止损 ${o.sl ?? 0}` : ''],
    ['胜率', finite(num(o.win_rate)) ? `${fmt(num(o.win_rate), 1)}%` : '—', '', finite(o.wins) ? `${o.wins} 胜 ${o.losses ?? 0} 负` : ''],
    ['盈亏比', ratio(num(o.payoff)), '', finite(num(o.avg_win)) || finite(num(o.avg_loss)) ? `均盈 ${finite(num(o.avg_win)) ? fmt(num(o.avg_win)) : '—'} / 均亏 ${finite(num(o.avg_loss)) ? fmt(num(o.avg_loss)) : '—'}` : '平均盈利 ÷ 平均亏损'],
    ['平均 R', finite(num(o.avg_r)) ? `${signed(num(o.avg_r))} R` : '—', tone(num(o.avg_r)), '每笔盈亏 ÷ 开仓风险'],
    ['已实现盈亏', finite(num(o.pnl)) ? `${signed(num(o.pnl))} U` : '—', tone(num(o.pnl)), finite(num(o.profit_factor)) ? `盈利因子 ${fmt(num(o.profit_factor))}` : ''],
    ['最大回撤', dd && finite(num(dd.pct)) ? `${fmt(num(dd.pct))}%` : '—', dd && num(dd.pct) > 0 ? 'down' : '', dd && finite(num(dd.usdt)) ? `权益曲线 −${fmt(num(dd.usdt))} U` : '按权益曲线'],
  ];
  const grid = `<div class="stat-grid">${cells.map(([k, v, c, sub]) => `<div><span>${k}</span><strong class="${c}">${v}</strong>${sub ? `<small>${esc(sub)}</small>` : ''}</div>`).join('')}</div>`;
  const seeds = s.by_strategy || [];
  const table = seeds.length ? `<div class="table-scroll"><table class="seed-table"><thead><tr><th>种子 / 策略</th><th>笔数</th><th>胜率</th><th>盈亏 USDT</th><th>盈亏比</th><th>平均 R</th></tr></thead><tbody>` +
    seeds.map(r => `<tr><td>${esc(r.key)}</td><td>${esc(r.trades)}</td><td>${finite(num(r.win_rate)) ? fmt(num(r.win_rate), 1) + '%' : '—'}</td>` +
      `<td class="${tone(num(r.pnl))}">${finite(num(r.pnl)) ? signed(num(r.pnl)) : '—'}</td><td>${ratio(num(r.payoff))}</td><td class="${tone(num(r.avg_r))}">${finite(num(r.avg_r)) ? signed(num(r.avg_r)) : '—'}</td></tr>`).join('') +
    '</tbody></table></div>' : '<p class="empty">按种子统计会在第一笔平仓后出现</p>';
  return grid + (seeds.length ? `<details class="seed-more"><summary class="seed-title">各种子表现（${seeds.length}）</summary>${table}</details>` : `<h3 class="seed-title">各种子表现</h3>` + table);
}

// ---- candle chart for a position / closed trade -------------------------------------------------
// What to draw: entry (and exit) markers and the stop / target lines. Works for a live position and a closed trade.
export function chartSubject(item, kind = 'position') {
  if (!item || !isInst(item.inst)) return null;
  const closed = kind === 'trade';
  const opened = Date.parse(item.opened_at), ended = closed ? Date.parse(item.closed_at) : NaN;
  const levels = [
    ['入场', num(closed ? item.entry : item.avgPx), 'entry'],
    ['止损', num(item.stop), 'stop'],
    ['止盈', num(item.target), 'target'],
    ...(closed ? [['出场', num(item.exit), 'exit']] : []),
  ].filter(([, v]) => finite(v) && v > 0).map(([title, price, role]) => ({ title, price, role }));
  return { inst: item.inst, side: sideNum(item.side), opened: finite(opened) ? opened : null, closed: finite(ended) ? ended : null, levels,
    title: `${coin(item.inst)} ${sideNum(item.side) === 1 ? '多' : '空'}${closed ? ' · 已平仓' : ' · 持仓中'}`,
    mark: closed ? null : num(item.mark ?? item.markPx) };
}
const BARS = [['15m', 15], ['1H', 60], ['4H', 240], ['1Dutc', 1440]];
// Pick a bar so the holding period spans at most ~80 bars; recent windows use market/candles (last 300 bars),
// older closed trades market/history-candles ending a little after the close.
export function candleRequest(subject, now = Date.now()) {
  const start = subject?.opened ?? now - 2 * 86400000, end = subject?.closed ?? now;
  const span = Math.max(0, end - start) / 60000;
  const [bar, mins] = BARS.find(([, m]) => span / m <= 80) || BARS.at(-1);
  const ms = mins * 60000;
  if (now - start + 20 * ms <= 300 * ms) return { path: 'market/candles', params: { instId: subject.inst, bar, limit: '300' }, bar };
  return { path: 'market/history-candles', params: { instId: subject.inst, bar, limit: '100', after: String(Math.min(now, end + 30 * ms)) }, bar };
}
const ROLE_COLOR = { entry: '#345db5', stop: '#c53045', target: '#087c50', exit: '#916000' };
export const levelColor = role => ROLE_COLOR[role] || '#536176';
// Fallback when candles cannot be loaded: the levels as a horizontal ladder (no chart library or network needed).
export function levelsLadderSVG(subject) {
  const rows = (subject?.levels || []).slice();
  if (finite(subject?.mark) && subject.mark > 0) rows.push({ title: '标记价', price: subject.mark, role: 'mark' });
  if (!rows.length) return '<p class="empty">这笔交易没有可显示的价位</p>';
  const vals = rows.map(r => r.price), lo = Math.min(...vals), hi = Math.max(...vals), pad = (hi - lo) * .12 || hi * .01;
  const W = 520, H = 220, y = v => 14 + (hi + pad - v) / (hi - lo + 2 * pad) * (H - 28);
  // Labels keep at least 16 px apart (close prices such as entry and mark would overlap); the lines stay exact.
  let last = -Infinity;
  return `<svg class="levels-ladder" viewBox="0 0 ${W} ${H + 16}" role="img" aria-label="入场 / 止损 / 止盈价位">` + rows.sort((a, b) => b.price - a.price).map(r => {
    const yy = y(r.price), ly = Math.max(yy, last + 16), c = levelColor(r.role); last = ly;
    return `<line x1="20" x2="${W - 150}" y1="${yy.toFixed(1)}" y2="${yy.toFixed(1)}" stroke="${c}" stroke-width="2"${r.role === 'mark' ? ' stroke-dasharray="4 4"' : ''}/>` +
      `<text x="${W - 140}" y="${(ly + 4).toFixed(1)}" fill="${c}">${esc(r.title)} ${esc(px(r.price))}</text>`;
  }).join('') + '</svg>';
}
// Markers for lightweight-charts: entry (and exit) placed on the bar that contains the time.
export function tradeMarkers(subject, bars) {
  if (!bars?.length) return [];
  const at = ms => { const t = ms / 1000; let pick = null; for (const b of bars) { if (b.time <= t) pick = b.time; else break; } return pick; };
  const out = [];
  if (subject.opened) { const t = at(subject.opened); if (t !== null) out.push({ time: t, position: subject.side === 1 ? 'belowBar' : 'aboveBar', color: levelColor('entry'), shape: subject.side === 1 ? 'arrowUp' : 'arrowDown', text: '入场' }); }
  if (subject.closed) { const t = at(subject.closed); if (t !== null) out.push({ time: t, position: subject.side === 1 ? 'aboveBar' : 'belowBar', color: levelColor('exit'), shape: 'circle', text: '出场' }); }
  return out.sort((a, b) => a.time - b.time);
}

// ---- server read-only API (/live.json) ----
// {snapshot, fills, trades} when the document is valid (fills / trades may be missing or invalid: null), else null.
export function splitLiveApi(doc) {
  if (!doc || typeof doc !== 'object' || doc.source !== 'okx-live-api' || !validLiveSnapshot(doc.snapshot)) return null;
  return { snapshot: doc.snapshot, fills: validLiveFills(doc.fills) ? doc.fills : null, trades: validLiveTrades(doc.trades) ? doc.trades : null,
    account: doc.api?.account === 'okx' ? 'okx' : 'file' };
}
// Server tickers (/tickers.json) in the shape of OKX market/tickers rows, or null.
export function serverTickerRows(doc, now = Date.now()) {
  if (!doc || typeof doc !== 'object' || !Array.isArray(doc.tickers) || !stamp(doc.updated_at)) return null;
  if (now - Date.parse(doc.updated_at) > API_FRESH) return null;
  const rows = doc.tickers.filter(r => r && isInst(r.instId) && num(r.last) > 0);
  return rows.length ? rows : null;
}
// Where the account and the prices come from, for the status pill and the connection badge.
//   source: 'api' | 'github' | null    quotes: 'ws' | 'rest' | 'server' | null
export function sourceText(source, account, push = false) {
  const live = push ? '持仓价格、浮盈与权益由服务器实时推送（约每秒）；' : '';
  if (source === 'api') return account === 'okx' ? `${live}实盘账户来自服务器只读接口（约每分钟刷新，只读、白名单字段、无密钥）。` : `${live}实盘账户来自服务器只读接口（服务器暂时读不到 OKX，显示最近一次交易程序快照）。`;
  if (source === 'github') return '服务器接口暂时连不上，实盘账户改用 GitHub live-data 分支（约每小时同步，只读、无密钥）。';
  return '正在读取实盘账户…';
}
export function connectionBadge({ ws = false, rest = false, server = false, push = false } = {}) {
  if (push) return { text: '实时推送', ok: true };
  if (ws) return { text: '行情实时', ok: true };
  if (rest) return { text: '行情轮询', ok: true };
  if (server) return { text: '服务器行情', ok: true };
  return { text: '行情断开', ok: false };
}

// One /stream message -> { marks: [[inst, price]], liveAt } for the given positions, or null when malformed / too old.
// Prices older than 30 s (or from a clock far ahead) are dropped, like the OKX WebSocket marks.
export function streamUpdate(body, insts, now = Date.now()) {
  if (!body || typeof body !== 'object' || !body.marks || typeof body.marks !== 'object' || Array.isArray(body.marks)) return null;
  const liveAt = stamp(body.live_at) ? body.live_at : null, ts = num(body.ts), wanted = new Set(insts);
  const fresh = finite(ts) && now - ts <= 30000 && ts - now <= 60000;
  const marks = fresh ? Object.entries(body.marks).filter(([k, v]) => isInst(k) && wanted.has(k) && finite(num(v)) && num(v) > 0).map(([k, v]) => [k, num(v)]) : [];
  return { marks, liveAt };
}

// ---- AI 节点状态 (snapshot.ai_status, tools/ai_status.py public_view): DeepSeek via OpenRouter + Grok heartbeat ----------
// Green / red dot with a text label (not colour only). The DeepSeek check runs hourly on the server; older than
// AI_STALE it is red (the timer stopped). A Grok delivery older than 24 h is red even if the file says otherwise.
export const AI_STALE = 3 * 3600000;
export const GROK_FRESH = 24 * 3600000;
const secs = v => finite(num(v)) ? `${fmt(num(v), num(v) < 10 ? 2 : 1)} 秒` : null;
const usd = v => finite(num(v)) ? `$${fmt(num(v), 2)}` : null;
const ago = (t, now) => { const ms = now - Date.parse(t); return finite(ms) ? ms : Infinity; };

// 实时盯盘 (tools/rt_watch.py via the read API's /rt.json, merged in as snapshot.rt_watch): would-trigger count per UTC day.
const RT_TYPES = { day_loss: '日亏预警', near_stop: '接近止损', adverse_r: '5 分钟逆向 0.5R', sharp_move: '急速逆向', stop_missing: '缺止损',
  btc_shock: 'BTC 异动' };
const RT_SUPPRESSED = { cooldown: '冷却中', signal_window: '信号窗口内', min_gap: '间隔不足 5 分钟', hourly_cap: '每小时上限', daily_cap: '每日上限' };
const RT_STALE = 3 * 60000;
export function rtNode(rt, now = Date.now()) {
  if (!rt || typeof rt !== 'object' || !stamp(rt.updated_at) || !['shadow', 'trigger'].includes(rt.mode)) return null;
  const old = ago(rt.updated_at, now) > RT_STALE;
  const ok = !old && rt.prices_ok === true && rt.summary_ok === true;
  const n = v => finite(num(v)) ? num(v) : 0;
  const ev = rt.last_event && typeof rt.last_event === 'object' && stamp(rt.last_event.ts) ? rt.last_event : null;
  const evText = ev ? `最近：${RT_TYPES[ev.type] || '事件'}${typeof ev.inst === 'string' && ev.inst !== '-' ? ' ' + ev.inst.replace('-USDT-SWAP', '') : ''} ${time(ev.ts)}` +
    (ev.would_trigger === true ? (rt.mode === 'shadow' ? '（影子：本应触发）' : '（已触发）') : `（未触发：${RT_SUPPRESSED[ev.suppressed] || '受限'}）`) : '今日暂无事件';
  return {
    id: 'rt', name: `实时盯盘 · ${rt.mode === 'shadow' ? '影子模式' : '触发模式'}`,
    role: rt.mode === 'shadow' ? '每 3 秒看 OKX 公共行情 · 只记录，不启动跟单' : '每 3 秒看 OKX 公共行情 · 必要时提前启动跟单',
    ok, checked: rt.updated_at,
    line: `今日（UTC）${rt.mode === 'shadow' ? '本应触发' : '触发'} ${n(rt.would_trigger_today)} 次 · 受限 ${n(rt.suppressed_today)} 次`,
    reason: ok ? null : old ? '超过 3 分钟没有心跳（盯盘服务可能停了）' : rt.prices_ok !== true ? '行情读取中断' : '实盘摘要过旧，暂停判断',
    meta: [evText].filter(Boolean),
  };
}

export function aiNodes(snapshot, now = Date.now()) {
  const ai = snapshot && typeof snapshot.ai_status === 'object' ? snapshot.ai_status : null;
  const rt = rtNode(snapshot && snapshot.rt_watch, now);
  if (!ai || (!ai.deepseek && !ai.grok)) return rt ? [rt] : [];
  const nodes = [];
  const d = ai.deepseek;
  if (d && typeof d === 'object') {
    const stale = !stamp(ai.checked_at) || ago(ai.checked_at, now) > AI_STALE;
    const ok = d.ok === true && !stale;
    const latency = secs(d.call_latency_s) ? `调用延迟 ${secs(d.call_latency_s)}` : secs(d.key_latency_s) ? `接口延迟 ${secs(d.key_latency_s)}` : null;
    const credit = finite(num(d.limit_remaining)) ? `剩余额度 ${usd(d.limit_remaining)}${finite(num(d.limit)) ? ' / ' + usd(d.limit) : ''}`
      : finite(num(d.usage)) ? `已用 ${usd(d.usage)}` : null;
    nodes.push({
      id: 'deepseek', name: 'DeepSeek V4 Flash', role: '快速开仓审批节点 · OpenRouter', ok,
      checked: stamp(ai.checked_at) ? ai.checked_at : null,
      line: d.line || '暂无调用',
      reason: ok ? null : stale ? '超过 3 小时未检查（检查任务可能停了）' : d.reason || '最近调用出错',
      meta: [d.key_ok === true ? '密钥有效' : d.key_ok === false ? `密钥无效${d.key_http ? `（HTTP ${d.key_http}）` : ''}` : null, latency, credit,
        stamp(d.last_call_at) ? `最近调用 ${time(d.last_call_at)}` : null].filter(Boolean),
    });
  }
  const g = ai.grok;
  if (g && typeof g === 'object') {
    const latest = grokDeliveries(snapshot)[0] || null;
    const delivered = latest ? latest.delivered_at : stamp(g.last_delivery_at) ? g.last_delivery_at : null;
    const fresh = delivered && ago(delivered, now) <= GROK_FRESH;
    const nf = snapshot && typeof snapshot.news_feed === 'object' ? snapshot.news_feed : null;
    const newsBad = Boolean(nf && (nf.ai_ok === false || nf.summary_stale === true));
    const ok = g.ok === true && fresh && g.web_ok === true && !newsBad;
    const evo = g.evolution && typeof g.evolution === 'object' ? g.evolution : null;
    nodes.push({
      id: 'grok', name: 'Grok 智能体 · 已接入', role: '新闻情绪分析 · 信号复核 · 策略进化复盘 / 提案', ok,
      checked: stamp(g.checked_at) ? g.checked_at : delivered,
      line: latest ? deliveryText(latest) : g.summary || '暂无交付',
      reason: ok ? null : newsBad ? (nf.ai_error || (nf.summary_stale ? '新闻摘要已过时（等待本地助手更新）' : '新闻 AI 摘要暂不可用')) : !delivered ? (g.reason || '暂无心跳') : !fresh ? '超过 24 小时未交付' : g.web_ok !== true ? '联网检查未通过' : g.reason || '状态异常',
      meta: [delivered ? `最近交付 ${time(delivered)}` : null, g.web_ok === true ? '联网正常' : g.web_ok === false ? '联网异常' : null,
        evo && (stamp(evo.last_reviewed_at) || finite(num(evo.pending_proposals)))
          ? `策略进化复盘 ${stamp(evo.last_reviewed_at) ? time(evo.last_reviewed_at) : '—'}${finite(num(evo.pending_proposals)) ? ` · 待定提案 ${num(evo.pending_proposals)}` : ''}` : null,
        '心跳 = 实际分析交付'].filter(Boolean),
    });
  }
  if (rt) nodes.push(rt);
  return nodes;
}

// ---- Grok agent deliveries (snapshot.ai_status.grok.history, newest first; old snapshots: the single summary) ---------
// Used by the AI 节点状态 panel and by the MODI mascot (speech bubble, status chip, "Grok" drawer tab).
export const GROK_KIND_ZH = { news: '新闻情绪', web: '联网分析', signal_review: '信号复核', evolution: '策略进化', latency: '开仓延迟实测', other: '分析' };
export const GROK_MOOD_FACE = { bearish: 'worried', bullish: 'happy', warning: 'alert', neutral: 'report', info: 'report' };
export const GROK_MOOD_ZH = { bearish: '偏空', bullish: '偏多', warning: '警示', neutral: '中性', info: '信息' };
export function grokDeliveries(snapshot, limit = 10) {
  const g = snapshot && snapshot.ai_status && typeof snapshot.ai_status.grok === 'object' ? snapshot.ai_status.grok : null;
  if (!g) return [];
  const rows = (Array.isArray(g.history) ? g.history : [])
    .filter(r => r && typeof r === 'object' && typeof r.summary === 'string' && r.summary && stamp(r.delivered_at) && typeof r.id === 'string')
    .map(r => ({ id: r.id, kind: GROK_KIND_ZH[r.kind] ? r.kind : 'other', delivered_at: r.delivered_at, summary: r.summary,
      mood: GROK_MOOD_FACE[r.mood] ? r.mood : null,
      points: Array.isArray(r.points) ? r.points.filter(p => typeof p === 'string' && p).slice(0, 5) : [] }));
  if (!rows.length && typeof g.summary === 'string' && g.summary && stamp(g.last_delivery_at))
    rows.push({ id: 'last-' + g.last_delivery_at, kind: GROK_KIND_ZH[g.kind] ? g.kind : 'other', delivered_at: g.last_delivery_at, summary: g.summary,
      mood: GROK_MOOD_FACE[g.mood] ? g.mood : null, points: [] });
  return rows.sort((a, b) => Date.parse(b.delivered_at) - Date.parse(a.delivered_at)).slice(0, limit);
}
export const deliveryText = d => `${GROK_KIND_ZH[d.kind] || '分析'} · ${clockHM(d.delivered_at)}：${d.summary}`;
const hm = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Bangkok', hour: '2-digit', minute: '2-digit', hour12: false });
export const clockHM = t => { const ms = Date.parse(t); return finite(ms) ? hm.format(ms) : '—'; };
// What the mascot shows for Grok: chip {ok, text}, the newest delivery as a bubble line with a face, and the list.
export function grokMascot(snapshot, now = Date.now()) {
  const nodes = aiNodes(snapshot, now), node = nodes.find(n => n.id === 'grok'), ds = nodes.find(n => n.id === 'deepseek');
  if (!node) return null;
  const g = snapshot.ai_status.grok, all = grokDeliveries(snapshot, 20), list = all.slice(0, 10), latest = list[0] || null;
  const delivered = latest ? latest.delivered_at : stamp(g.last_delivery_at) ? g.last_delivery_at : null;
  const byId = new Map(all.map(d => [d.id, d]));
  const pins = (Array.isArray(g.pins) ? g.pins : []).filter(p => p && typeof p.id === 'string' && stamp(p.at) && (typeof p.note === 'string' || byId.has(p.ref)))
    .map(p => ({ id: 'grok-' + p.id, source: 'grok', at: p.at, text: typeof p.note === 'string' ? p.note : deliveryText(byId.get(p.ref)) }));
  const face = !node.ok ? { state: 'offline', label: 'Grok 异常', message: `Grok 心跳异常：${node.reason || '状态异常'}` }
    : latest ? { state: GROK_MOOD_FACE[latest.mood] || 'idle', label: `Grok · ${GROK_MOOD_ZH[latest.mood] || GROK_KIND_ZH[latest.kind] || '分析'}`, message: deliveryText(latest) }
    : { state: 'idle', label: 'Grok 待命', message: 'Grok 已接入，等待下一次分析交付' };
  return {
    ok: node.ok, deliveries: list, face, pins,
    news: all.find(d => d.kind === 'news') || null,
    feed: snapshot?.news_feed && Array.isArray(snapshot.news_feed.items) ? snapshot.news_feed : null,
    web: list,
    heartbeat: { ok: node.ok, reason: node.reason, delivered, checked: node.checked, web_ok: g.web_ok === true ? true : g.web_ok === false ? false : null,
      age_h: delivered ? Math.max(0, (now - Date.parse(delivered)) / 3600000) : null, stale: !delivered || ago(delivered, now) > GROK_FRESH },
    deepseek: ds ? { ok: ds.ok, text: `DeepSeek 快速开仓审批：${ds.ok ? '正常' : '异常'}${ds.meta.length ? ' · ' + ds.meta.slice(0, 2).join(' · ') : ''}` } : null,
    chip: { ok: node.ok, text: `Grok ${node.ok ? '●' : '○'} ${delivered ? clockHM(delivered) : '—'}`,
      title: `Grok 智能体${node.ok ? '正常' : '异常'}${delivered ? ' · 最近交付 ' + clockHM(delivered) + '（UTC+7）' : ''}` },
    latest: latest ? { id: latest.id, text: `Grok · ${deliveryText(latest)}`, mood: GROK_MOOD_FACE[latest.mood] || 'report' } : null,
  };
}
// Each delivery is announced once: returns the latest delivery when its id differs from the stored seen id.
export const grokToAnnounce = (info, seenId) => info && info.latest && info.latest.id !== seenId ? info.latest : null;

export function aiStatusMarkup(snapshot, now = Date.now()) {
  const nodes = aiNodes(snapshot, now);
  if (!nodes.length) return '<p class="muted ai-wait" role="status">等待 AI 节点数据</p>';
  return `<ul class="ai-nodes">${nodes.map(n => `<li class="ai-node" data-node="${esc(n.id)}" data-state="${n.ok ? 'ok' : 'bad'}">` +
    `<div class="ai-node-head"><i class="ai-dot" aria-hidden="true"></i><b>${esc(n.name)}</b><span class="ai-node-state">${n.ok ? '正常' : '异常'}</span></div>` +
    `<small class="ai-node-role muted">${esc(n.role)} · 检查 ${n.checked ? esc(time(n.checked)) : '—'}</small>` +
    `<p class="ai-node-line">${esc(n.line)}</p>` +
    (n.reason ? `<p class="ai-node-reason">${esc(n.reason)}</p>` : '') +
    (n.meta.length ? `<p class="ai-node-meta muted">${n.meta.map(esc).join(' · ')}</p>` : '') +
    '</li>').join('')}</ul>`;
}

// ---- 总开关 (snapshot.master_switch; writes only through the authenticated read API) ----
// Header (top-right): compact iOS-style 实盘 toggle + ON/OFF; the six module dots and last switch time live in #hm-pop.
const MASTER_MODULES = [['ai_gate', 'AI 审批'], ['signal_quality', '信号质量'], ['anomaly', '盘中异动'],
  ['news', '新闻'], ['strategy_evolution', '策略进化日志'], ['entries', '开仓开关']];
export function masterSwitchMarkup(snapshot, now = Date.now()) {
  const sw = snapshot && typeof snapshot.master_switch === 'object' ? snapshot.master_switch : null;
  const master = sw && (sw.master === 'on' || sw.master === 'off') ? sw.master : null;
  const on = master === 'on', word = master ? (on ? 'ON' : 'OFF') : '—';
  const toggle = master
    ? `<button class="hm-toggle" type="button" role="switch" aria-checked="${on}" data-master="${on ? 'off' : 'on'}" data-master-state="${master}" aria-label="实盘总开关：${on ? '开' : '关'}，点按${on ? '关闭' : '开启'}" aria-describedby="hm-pop"><span class="hm-knob" aria-hidden="true"></span></button>`
    : '<button class="hm-toggle" type="button" role="switch" aria-checked="false" data-master-state="unknown" disabled aria-label="实盘总开关状态未知"><span class="hm-knob" aria-hidden="true"></span></button>';
  let pop;
  if (!sw) pop = '<p class="hm-pop-empty">总开关状态暂不可用；控制功能仅在服务器接口在线时开放。</p>';
  else {
    const modules = MASTER_MODULES.map(([key, label]) => {
      const active = sw.modules && typeof sw.modules[key] === 'boolean' ? sw.modules[key] : null;
      return `<li data-state="${active === true ? 'on' : active === false ? 'off' : 'unknown'}"><i aria-hidden="true"></i><span>${esc(label)}</span><b>${active === true ? '启用' : active === false ? '停用' : '未知'}</b></li>`;
    }).join('');
    const changed = typeof sw.changed_at === 'string' && stamp(sw.changed_at) ? time(sw.changed_at) : '—';
    const applied = sw.applied_state === 'pending' ? '正在生效' : sw.applied_state === 'applied' ? '已应用' :
      sw.applied_state === 'invalid' ? '控制文件异常，按关闭处理' : sw.applied_state === 'unconfigured' ? '尚未配置' : '';
    const initialize = !master && ['unconfigured', 'invalid'].includes(sw.applied_state) ? '<div class="hm-init"><button type="button" data-master="off">设为关</button><button type="button" data-master="on">设为开</button></div>' : '';
    pop = `<p class="hm-pop-title"><b>实盘总开关：${master ? (on ? '开' : '关') : '未知'}</b></p><ul class="hm-modules">${modules}</ul>` +
      `<p class="hm-pop-meta">最近切换 ${esc(changed)}（UTC+7）${sw.rev ? ` · 版本 ${esc(sw.rev)}` : ''}${applied ? ` · ${esc(applied)}` : ''}</p>` +
      '<p class="hm-pop-meta">关闭仅暂停开仓；持仓与止损管理继续运行。</p>' + initialize;
  }
  return `<span class="hm-label" aria-hidden="true">实盘</span>${toggle}<span class="hm-state" data-master-state="${master || 'unknown'}" aria-hidden="true">${word}</span>` +
    `<button class="hm-info" type="button" data-master-info aria-expanded="false" aria-controls="hm-pop" aria-label="查看总开关模块状态">i</button>` +
    `<div id="hm-pop" class="hm-pop" role="tooltip" hidden>${pop}</div>`;
}
