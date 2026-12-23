// 系统管控台 + 首页状态条（读取新加坡服务器只读 /m2a.json 与 /healthz；不发送任何写请求）
const API_BASE = 'https://139-180-146-42.sslip.io/';
const M2A_URL = API_BASE + 'm2a.json';

const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const num = v => (v === null || v === undefined || v === '' || typeof v === 'boolean') ? NaN : Number(v);
const fin = v => Number.isFinite(num(v));
const fmtNum = (v, d = 2) => fin(v) ? num(v).toLocaleString('zh-CN', { minimumFractionDigits: d, maximumFractionDigits: d }) : '—';
const fmtPx = v => {
  const n = num(v);
  if (!Number.isFinite(n)) return '—';
  const d = Math.abs(n) >= 100 ? 2 : Math.abs(n) >= 1 ? 4 : Math.abs(n) >= 0.01 ? 5 : 6;
  return n.toLocaleString('zh-CN', { minimumFractionDigits: d, maximumFractionDigits: d });
};
const fmtR = v => fin(v) ? (num(v) > 0 ? '+' : num(v) < 0 ? '−' : '') + fmtNum(Math.abs(num(v)), 2) + 'R' : '—';
const fmtPct = v => fin(v) ? (num(v) > 0 ? '+' : num(v) < 0 ? '−' : '') + fmtNum(Math.abs(num(v)), 2) + '%' : '—';
const tone = v => fin(v) ? (num(v) > 0 ? 'up' : num(v) < 0 ? 'down' : '') : '';
const hm = t => { const m = String(t || '').match(/(\d{2}-\d{2}) (\d{2}:\d{2})/); return m ? m[1] + ' ' + m[2] : '—'; };
const hms = t => { const m = String(t || '').match(/(\d{2}:\d{2}:\d{2})/); return m ? m[1] : '—'; };
const macroText = m => m === 1 ? '偏多' : m === -1 ? '偏空' : m === 0 ? '观望' : '—';

let m2aData = null;
let m2aError = null;
let m2aBusy = false;
let lastLive = null;
let apiHealth = null;      // /healthz result: {ok, age_s} or {error}
let apiCheckedAt = 0;
let hoverIdx = null;
const openState = {};     // remember <details> open state across refreshes

export function getM2aData() { return m2aData; }

async function getJson(url) {
  const res = await fetch(url, { cache: 'no-store' });
  if (!res.ok) throw new Error('HTTP ' + res.status);
  return res.json();
}

export async function refreshM2aPanel(liveSnap = null) {
  if (liveSnap) lastLive = liveSnap;
  if (m2aBusy) return m2aData;
  m2aBusy = true;
  const jobs = [
    getJson(M2A_URL).then(j => {
      if (j && j.error) throw new Error(j.error);
      m2aData = j; m2aError = null;
    }).catch(err => { m2aError = (err && err.message) || '读取失败'; }),
  ];
  if (Date.now() - apiCheckedAt > 25000) {
    apiCheckedAt = Date.now();
    jobs.push(getJson(API_BASE + 'healthz').then(j => { apiHealth = j && j.ok ? { ok: true, age_s: j.age_s, at: Date.now() } : { ok: false, at: Date.now() }; })
      .catch(() => { apiHealth = { ok: false, at: Date.now() }; }));
  }
  try { await Promise.all(jobs); } finally {
    m2aBusy = false;
    renderM2aViews(lastLive);
  }
  return m2aData;
}

export function renderM2aViews(liveSnap = null) {
  if (liveSnap) lastLive = liveSnap;
  renderStatusPill();
  renderHomeBanner(lastLive);
  renderControlPage(lastLive);
}

function masterOff(live) {
  const m = live && live.master_switch ? live.master_switch.master : (m2aData && m2aData.health ? m2aData.health.master_switch : null);
  if (m === 'off') return true;
  if (m === 'on') return false;
  return live ? Boolean(live.paused) : null;
}

function shadowState() {
  if (!m2aData) return m2aError ? 'error' : 'loading';
  const age = m2aData.health ? num(m2aData.health.heartbeat_age_sec) : NaN;
  if (Number.isFinite(age)) return age > 180 ? 'stale' : 'active';
  return 'active';
}

function renderStatusPill() {
  const pill = document.getElementById('status-pill'), label = document.getElementById('status-pill-label');
  if (!pill || !label) return;
  const off = masterOff(lastLive);
  const sh = shadowState();
  const alerts = m2aData && m2aData.health ? (m2aData.health.alerts || []) : [];
  const parts = [off === true ? '实盘已暂停' : off === false ? '实盘自动开单开启' : '实盘状态读取中'];
  parts.push(sh === 'active' ? 'M2a 影子运行中' : sh === 'stale' ? 'M2a 影子心跳超时' : sh === 'error' ? 'M2a 数据读取失败' : 'M2a 读取中');
  if (alerts.length) parts.push(alerts.length + ' 条告警');
  const pillStale = pill.classList.contains('stale');
  if (pillStale) parts.push('实盘数据离线');
  const text = '● ' + parts.join(' · ');
  if (label.textContent !== text) label.textContent = text;
  pill.classList.toggle('ug-warn', sh === 'stale' || sh === 'error' || alerts.length > 0 || off === false);
}

function renderHomeBanner(live) {
  const el = document.getElementById('m2a-home-banner');
  if (!el) return;
  const d = m2aData;
  const s = (d && d.summary) || {};
  const html = '<div class="ug-strip-items">' +
    '<span><small>M2a 影子净值</small><b class="' + tone(s.net_r) + '">' + fmtR(s.net_r) + '</b></span>' +
    '<span><small>影子持仓</small><b>' + esc(s.open_count ?? '—') + ' / ' + esc(s.max_total ?? '—') + '</b></span>' +
    '<span><small>BTC 大周期</small><b class="' + (d && d.btc_macro === 1 ? 'up' : d && d.btc_macro === -1 ? 'down' : '') + '">' + esc(d ? (d.btc_macro_text || '—') : (m2aError ? '读取失败' : '读取中')) + '</b></span>' +
    (d && d.last_closed_bar_close_utc7 ? '<span class="ug-strip-time"><small>最近判断</small><b>' + esc(hm(d.last_closed_bar_close_utc7)) + '</b></span>' : '') +
    '</div><a class="ug-strip-link" href="#/control">系统管控 ›</a>';
  if (el.innerHTML !== html) el.innerHTML = html;
}

// ---------- 系统管控 ----------
function healthItems(live) {
  const d = m2aData || {};
  const h = d.health || {};
  const off = masterOff(live);
  const items = [];
  items.push({ k: '自动开单', v: off === true ? 'OFF · 已暂停' : off === false ? 'ON · 开启' : '读取中', tone: off === false ? 'warn' : 'ok' });
  const age = fin(h.heartbeat_age_sec) ? num(h.heartbeat_age_sec) : null;
  const sh = shadowState();
  items.push({ k: 'M2a 影子服务', v: sh === 'error' ? '读取失败' : sh === 'loading' ? '读取中' : (sh === 'stale' ? '心跳超时' : '运行中'),
    sub: age !== null ? '心跳 ' + (age < 90 ? age + ' 秒前' : Math.round(age / 60) + ' 分钟前') : '', tone: sh === 'active' ? 'ok' : sh === 'loading' ? 'wait' : 'bad' });
  const lag = fin(h.bar_lag_min) ? num(h.bar_lag_min) : null;
  const behind = fin(h.bar_behind_min) ? num(h.bar_behind_min) : null;
  items.push({ k: '15 分钟 K 线', v: d.last_closed_bar_close_utc7 ? hm(d.last_closed_bar_close_utc7) + ' 收盘' : '—',
    sub: lag !== null ? (behind !== null && behind > 20 ? '滞后 ' + Math.round(behind) + ' 分钟' : '已同步 · ' + Math.round(lag) + ' 分钟前') : '',
    tone: behind !== null && behind > 20 ? 'warn' : d.last_closed_bar_close_utc7 ? 'ok' : 'wait' });
  items.push({ k: '手动仓位保护', v: '已开启 · 仅只读', sub: manualDesc(live), tone: 'ok' });
  const apiOk = apiHealth ? apiHealth.ok : null;
  items.push({ k: '只读数据接口', v: apiOk === null ? '检测中' : apiOk ? '正常' : '异常',
    sub: apiOk && fin(apiHealth.age_s) ? '账户数据 ' + Math.round(num(apiHealth.age_s)) + ' 秒前更新' : '', tone: apiOk === null ? 'wait' : apiOk ? 'ok' : 'bad' });
  items.push({ k: '服务内存', v: fin(h.mem_mb) ? fmtNum(h.mem_mb, 0) + ' MB' : '—', sub: fin(h.mem_limit_mb) ? '上限 ' + fmtNum(h.mem_limit_mb, 0) + ' MB' : '',
    tone: fin(h.mem_mb) && num(h.mem_mb) > 100 ? 'warn' : 'ok' });
  return items;
}

function manualDesc(live) {
  const list = ((live && live.positions) || []).filter(p => p.ours === false);
  if (!live) return '';
  return list.length ? '手动仓：' + list.map(p => String(p.inst || '').replace('-USDT-SWAP', '') + ' ' + (p.side === 'long' ? '多' : '空')).join('、') : '当前无手动仓位';
}

function collectAlerts() {
  const out = [];
  const h = m2aData && m2aData.health;
  if (h && Array.isArray(h.alerts)) for (const a of h.alerts) out.push(a);
  if (m2aError && m2aData) out.push({ severity: 'warning', message: '最新一次读取影子数据失败（' + m2aError + '），下方为上次成功读取的数据' });
  if (apiHealth && !apiHealth.ok) out.push({ severity: 'warning', message: '只读数据接口健康检查未通过' });
  return out;
}

function renderHealth(live) {
  const alerts = collectAlerts();
  const h = (m2aData && m2aData.health) || {};
  const banner = alerts.length
    ? '<div class="ug-alert ug-alert-bad"><b>' + alerts.length + ' 条告警</b><ul>' + alerts.map(a => '<li>' + esc(a.message || a.code) + '</li>').join('') + '</ul></div>'
    : '<div class="ug-alert ug-alert-ok"><i></i><b>一切正常</b><span>0 条告警</span></div>';
  const cells = healthItems(live).map(it =>
    '<div class="ug-hc ug-' + it.tone + '"><small>' + esc(it.k) + '</small><strong><i></i>' + esc(it.v) + '</strong>' + (it.sub ? '<span>' + esc(it.sub) + '</span>' : '') + '</div>').join('');
  return '<section class="ug-card" id="ug-health"><div class="ug-card-head"><h2>异常监控与系统健康</h2>' +
    '<div class="ug-head-right"><span class="ug-muted">' + (h.checked_utc7 ? '检查于 ' + esc(hms(h.checked_utc7)) : '') + '</span><button id="m2a-refresh-btn" class="ug-btn" type="button">刷新</button></div></div>' +
    banner + '<div class="ug-health-grid">' + cells + '</div>' +
    '<p class="ug-foot">告警规则：心跳超过 180 秒、K 线同步滞后超过 20 分钟、服务内存超过 100 MB、接口异常、实盘下单被启用。</p></section>';
}

function curvePoints() {
  const c = m2aData && m2aData.curve;
  return c && Array.isArray(c.points) ? c.points.filter(p => fin(p.net_r) && fin(p.t)) : [];
}

function renderCurve() {
  const d = m2aData || {};
  const s = d.summary || {};
  const c = d.curve || {};
  const pts = curvePoints();
  const kpis = '<div class="ug-kpis">' +
    '<div class="ug-kpi ug-kpi-main"><small>影子净收益</small><strong class="' + tone(s.net_r) + '">' + fmtR(s.net_r) + '</strong><span>已实现 + 当前浮盈</span></div>' +
    '<div class="ug-kpi"><small>已实现</small><strong class="' + tone(s.realized_r) + '">' + fmtR(s.realized_r) + '</strong><span>' + esc(s.closed_count ?? 0) + ' 笔已平仓 · 胜 ' + esc(s.win_count ?? 0) + ' / 负 ' + esc(s.loss_count ?? 0) + '</span></div>' +
    '<div class="ug-kpi"><small>持仓浮盈</small><strong class="' + tone(s.unrealized_r) + '">' + fmtR(s.unrealized_r) + '</strong><span>' + esc(s.open_count ?? 0) + ' / ' + esc(s.max_total ?? '—') + ' 仓 · 多 ' + esc(s.long_count ?? 0) + ' · 空 ' + esc(s.short_count ?? 0) + '</span></div>' +
    '<div class="ug-kpi"><small>曲线最大回撤</small><strong>' + (fin(c.max_drawdown_r) ? '−' + fmtNum(c.max_drawdown_r, 2) + 'R' : '—') + '</strong><span>' + (pts.length ? pts.length + ' 个 15 分钟收盘点' : '') + '</span></div>' +
    '</div>';
  const chart = pts.length >= 2 ? '<div class="ug-chart" id="ug-chart">' + curveSvg(pts) + '<div class="ug-tip" id="ug-tip" hidden></div></div>'
    : '<p class="ug-empty">' + (d.curve ? '曲线数据积累中' : '服务器尚未提供曲线数据') + '</p>';
  const closed = d.closed_trades || [];
  const rows = closed.length ? closed.map(t => '<tr><td><b>' + esc(t.coin) + '</b></td><td><span class="ug-side ' + (t.side === 1 ? 'up' : 'down') + '">' + esc(t.direction) + '</span></td>' +
    '<td class="num">' + fmtPx(t.entry) + '</td><td class="num">' + fmtPx(t.exit) + '</td><td class="num ' + tone(t.net_r) + '"><b>' + fmtR(t.net_r) + '</b></td>' +
    '<td class="ug-muted">' + esc(t.via || '—') + '</td><td class="ug-muted">' + esc(hm(t.exit_utc7)) + '</td></tr>').join('')
    : '<tr><td colspan="7" class="ug-empty">暂无已平仓记录</td></tr>';
  return '<section class="ug-card" id="ug-curve"><div class="ug-card-head"><h2>M2a 影子盘收益曲线</h2><span class="ug-muted">单位 R · 按每根 15 分钟收盘记录' + (d.started_at_utc7 ? ' · 自 ' + esc(hm(d.started_at_utc7)) + ' 起' : '') + '</span></div>' +
    kpis + chart +
    '<h3 class="ug-sub">已平仓影子交易 <span class="ug-count">' + closed.length + '</span></h3>' +
    '<div class="ug-table-wrap"><table class="ug-table"><thead><tr><th>币种</th><th>方向</th><th class="num">开仓价</th><th class="num">平仓价</th><th class="num">净收益</th><th>平仓方式</th><th>平仓时间</th></tr></thead><tbody>' + rows + '</tbody></table></div></section>';
}

// The plot SVG stretches to the plot area (preserveAspectRatio="none"), so nothing with a shape lives inside it:
// axis labels and the end-point dot are HTML on top, positioned in % of the plot area, so text never scales or squashes.
const CW = 800, CH = 260, PL = 0, PR = 0, PT = 0, PB = 0;
function curveGeom(pts) {
  const xs = pts.map(p => num(p.t));
  const ys = pts.map(p => num(p.net_r)).concat([0]);
  let ymin = Math.min(...ys), ymax = Math.max(...ys);
  const pad = Math.max(0.25, (ymax - ymin) * 0.12);
  ymin -= pad; ymax += pad;
  const xmin = xs[0], xmax = xs[xs.length - 1];
  const X = t => PL + (xmax === xmin ? 0 : (t - xmin) / (xmax - xmin)) * (CW - PL - PR);
  const Y = v => PT + (ymax - v) / (ymax - ymin) * (CH - PT - PB);
  return { X, Y, ymin, ymax, xmin, xmax };
}
const pctX = x => (x / CW * 100).toFixed(2) + '%', pctY = y => (y / CH * 100).toFixed(2) + '%';
function curveSvg(pts) {
  const g = curveGeom(pts);
  const line = pts.map((p, i) => (i ? 'L' : 'M') + g.X(num(p.t)).toFixed(1) + ' ' + g.Y(num(p.net_r)).toFixed(1)).join(' ');
  const area = line + ' L' + g.X(g.xmax).toFixed(1) + ' ' + g.Y(0).toFixed(1) + ' L' + g.X(g.xmin).toFixed(1) + ' ' + g.Y(0).toFixed(1) + ' Z';
  const ticks = 4;
  let grid = '', yl = '';
  for (let k = 0; k <= ticks; k++) {
    const v = g.ymin + (g.ymax - g.ymin) * k / ticks;
    const y = g.Y(v);
    grid += '<line class="ug-grid" x1="' + PL + '" x2="' + (CW - PR) + '" y1="' + y.toFixed(1) + '" y2="' + y.toFixed(1) + '"/>';
    yl += '<span class="ug-axis ug-axis-y" style="top:' + pctY(y) + '">' + (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v).toFixed(1) + '</span>';
  }
  const zero = g.Y(0).toFixed(1);
  const n = Math.min(5, pts.length);
  let xl = '';
  for (let k = 0; k < n; k++) {
    const p = pts[Math.round(k * (pts.length - 1) / (n - 1 || 1))];
    const anchor = k === 0 ? 'start' : k === n - 1 ? 'end' : 'mid';
    xl += '<span class="ug-axis ug-axis-x ug-' + anchor + (k && k < n - 1 ? ' ug-axis-inner' : '') + '" style="left:' + pctX(g.X(num(p.t))) + '">' + esc(hm(p.time_utc7)) + '</span>';
  }
  const last = pts[pts.length - 1];
  const lastUp = num(last.net_r) >= 0;
  const col = lastUp ? 'var(--green-fill,#34c759)' : 'var(--red-fill,#ff3b30)';
  return '<div class="ug-plot"><svg viewBox="0 0 ' + CW + ' ' + CH + '" preserveAspectRatio="none" role="img" aria-label="M2a 影子盘累计净收益曲线">' +
    '<defs><linearGradient id="ug-grad" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="' + col + '" stop-opacity=".20"/><stop offset="1" stop-color="' + col + '" stop-opacity="0"/></linearGradient></defs>' +
    grid + '<line class="ug-zero" x1="' + PL + '" x2="' + (CW - PR) + '" y1="' + zero + '" y2="' + zero + '"/>' +
    '<path d="' + area + '" fill="url(#ug-grad)"/><path d="' + line + '" class="ug-line ' + (lastUp ? 'up' : 'down') + '" vector-effect="non-scaling-stroke"/>' +
    '<line class="ug-hover" id="ug-hover" y1="' + PT + '" y2="' + (CH - PB) + '" hidden/></svg>' +
    '<i class="ug-dot ' + (lastUp ? 'up' : 'down') + '" style="left:' + pctX(g.X(num(last.t))) + ';top:' + pctY(g.Y(num(last.net_r))) + '" aria-hidden="true"></i>' +
    '<div class="ug-axes" aria-hidden="true">' + yl + xl + '</div></div>';
}

function bindChart() {
  const box = document.getElementById('ug-chart');
  if (!box) return;
  const pts = curvePoints();
  const tip = document.getElementById('ug-tip');
  const hover = document.getElementById('ug-hover');
  const svg = box.querySelector('svg');
  if (!svg || pts.length < 2) return;
  const g = curveGeom(pts);
  const show = clientX => {
    const r = svg.getBoundingClientRect();
    const vx = (clientX - r.left) / r.width * CW;
    let best = 0, bd = Infinity;
    pts.forEach((p, i) => { const dd = Math.abs(g.X(num(p.t)) - vx); if (dd < bd) { bd = dd; best = i; } });
    const p = pts[best];
    const x = g.X(num(p.t));
    hover.removeAttribute('hidden'); hover.setAttribute('x1', x); hover.setAttribute('x2', x);
    tip.hidden = false;
    tip.innerHTML = '<b>' + esc(hm(p.time_utc7)) + '</b><span>净收益 <strong class="' + tone(p.net_r) + '">' + fmtR(p.net_r) + '</strong></span>' +
      '<span>已实现 ' + fmtR(p.realized_r) + ' · 浮盈 ' + fmtR(p.unrealized_r) + '</span>' +
      '<span>持仓 ' + esc(p.open_count ?? '—') + ' 个 · BTC ' + esc(macroText(p.btc_macro)) + '</span>';
    const br = box.getBoundingClientRect(), px = r.left - br.left + x / CW * r.width;
    const right = px + 12 + tip.offsetWidth > br.width - 4;   // flip to the left of the cursor near the right edge
    tip.style.left = Math.max(4, right ? px - 12 - tip.offsetWidth : px + 12) + 'px';
  };
  box.addEventListener('pointermove', e => show(e.clientX));
  box.addEventListener('pointerdown', e => show(e.clientX));
  box.addEventListener('pointerleave', () => { tip.hidden = true; hover.setAttribute('hidden', ''); });
}

function renderParams() {
  const d = m2aData || {};
  const p = d.params;
  if (!p) return '<section class="ug-card"><div class="ug-card-head"><h2>策略参数与风控规则</h2></div><p class="ug-empty">服务器尚未提供参数数据</p></section>';
  const e = p.entry || {}, st = p.stop || {}, rk = p.risk || {}, mf = p.macro_filter || {};
  const cell = (k, v, sub) => '<div class="ug-pc"><small>' + esc(k) + '</small><strong>' + v + '</strong>' + (sub ? '<span>' + esc(sub) + '</span>' : '') + '</div>';
  const grid = '<div class="ug-param-grid">' +
    cell('扫描周期', esc(p.timeframe || '—'), '收盘后约 ' + esc(p.close_delay_sec ?? '—') + ' 秒判断 · 每 ' + esc(p.price_poll_sec ?? '—') + ' 秒检查止损') +
    cell('宏观过滤', esc(mf.basis || 'BTC') + ' ' + esc(mf.ema_fast_hours ?? '—') + 'h / ' + esc(mf.ema_slow_hours ?? '—') + 'h EMA', '偏多只做多 · 偏空只做空 · 矛盾观望') +
    cell('入场逻辑', esc(e.channel_hours ?? '—') + 'h 通道突破', '顺个币 ' + esc(e.trend_ema_hours ?? '—') + 'h EMA · 偏离不超过 ' + esc(e.max_extension_atr ?? '—') + '×1H ATR') +
    cell('初始止损', esc(st.init_atr_mult ?? '—') + '×1H ATR', '限制在 ' + esc(st.min_stop_pct ?? '—') + '% ~ ' + esc(st.max_stop_pct ?? '—') + '%') +
    cell('移动止损', esc(st.trail_channel_hours ?? '—') + 'h 反向通道', '只收紧 · 无固定止盈') +
    cell('最大总持仓', esc(rk.max_total ?? '—') + ' 仓') +
    cell('同向持仓上限', esc(rk.max_same_side ?? '—') + ' 仓', '4h 相关性 ≥ ' + esc(rk.corr_threshold ?? '—') + ' 的同向最多 ' + esc(rk.corr_max_same_side ?? '—') + ' 个') +
    cell('止损后冷却', esc(rk.cooldown_hours ?? '—') + ' 小时', esc(rk.cooldown_bars ?? '—') + ' 根 15 分钟 · 往返成本 ' + esc(rk.round_trip_cost_pct ?? '—') + '%') +
    cell('执行模式', esc(p.execution_mode_text || '只读影子观察，零实盘下单')) +
    '</div>';
  const uni = p.universe || d.universe || [];
  const rules = (d.rules || []).map(r => '<li>' + esc(r) + '</li>').join('');
  const more = '<details class="ug-details" data-keep="params"' + (openState.params ? ' open' : '') + '><summary>品种池（' + uni.length + ' 个）与完整规则</summary>' +
    '<div class="ug-coins">' + uni.map(c => '<span>' + esc(c) + '</span>').join('') + '</div>' + (rules ? '<ul class="ug-rules">' + rules + '</ul>' : '') + '</details>';
  return '<section class="ug-card" id="ug-params"><div class="ug-card-head"><h2>策略参数与风控规则</h2><span class="ug-muted">来自当前运行的策略配置</span></div>' + grid + more + '</section>';
}

function renderPositions() {
  const d = m2aData || {};
  const pos = d.positions || [];
  const rows = pos.length ? pos.map(p => '<tr><td><b>' + esc(p.coin) + '</b></td><td><span class="ug-side ' + (p.side === 1 ? 'up' : 'down') + '">' + esc(p.direction) + '</span></td>' +
    '<td class="num">' + fmtPx(p.entry) + '</td><td class="num">' + fmtPx(p.mark) + '</td><td class="num">' + fmtPx(p.stop) + (p.trailed ? '<span class="ug-tag">已移动</span>' : '') + '</td>' +
    '<td class="num ' + tone(p.upl_r) + '"><b>' + fmtR(p.upl_r) + '</b><small>' + fmtPct(p.upl_pct) + '</small></td>' +
    '<td class="ug-muted">' + esc(hm(p.entry_utc7)) + '</td></tr>').join('')
    : '<tr><td colspan="7" class="ug-empty">当前无影子持仓，等待符合条件的 15 分钟突破</td></tr>';
  const judges = d.recent_judges || [];
  const jrow = j => {
    const opened = (j.opened || []).length ? '<span class="ug-tag ug-tag-ok">新开 ' + esc(j.opened.join('、')) + '</span>' : '';
    const rej = (j.rejected || []).map(r => '<span class="ug-rej">' + esc(r.coin) + esc(r.direction) + '：' + esc(r.reason) + '</span>').join('');
    return '<li><div class="ug-j-head"><b>' + esc(hm(j.bar_close_utc7)) + '</b><span class="ug-muted">BTC ' + esc(j.btc_macro_text || '—') + '</span>' + opened + '</div>' +
      '<div class="ug-j-body">' + (rej || '<span class="ug-muted">' + esc(j.note || '无新信号') + '</span>') + '</div></li>';
  };
  const first = judges.slice(0, 6), rest = judges.slice(6);
  const jlist = judges.length ? '<ul class="ug-judges">' + first.map(jrow).join('') + '</ul>' +
    (rest.length ? '<details class="ug-details" data-keep="judges"' + (openState.judges ? ' open' : '') + '><summary>更早的 ' + rest.length + ' 根</summary><ul class="ug-judges">' + rest.map(jrow).join('') + '</ul></details>' : '')
    : '<p class="ug-empty">暂无判断记录</p>';
  return '<div class="ug-two"><section class="ug-card" id="ug-positions"><div class="ug-card-head"><h2>当前影子持仓 <span class="ug-count">' + pos.length + '</span></h2></div>' +
    '<div class="ug-table-wrap"><table class="ug-table"><thead><tr><th>币种</th><th>方向</th><th class="num">入场价</th><th class="num">现价</th><th class="num">移动止损价</th><th class="num">浮盈 R / %</th><th>开仓时间</th></tr></thead><tbody>' + rows + '</tbody></table></div></section>' +
    '<section class="ug-card" id="ug-judges"><div class="ug-card-head"><h2>最近 15 分钟判断</h2></div>' + jlist + '</section></div>';
}

function renderControlPage(live) {
  const root = document.getElementById('control-root');
  if (!root) return;
  if (!m2aData && m2aError) {
    root.innerHTML = '<section class="ug-card"><div class="ug-alert ug-alert-bad"><b>暂时无法读取影子数据</b><span>' + esc(m2aError) + '</span></div><button id="m2a-refresh-btn" class="ug-btn" type="button">重试</button></section>';
    bindRefresh();
    return;
  }
  if (!m2aData) {
    if (!root.innerHTML) root.innerHTML = '<p class="ug-empty">正在加载系统状态…</p>';
    return;
  }
  root.querySelectorAll('details[data-keep]').forEach(el => { openState[el.dataset.keep] = el.open; });
  root.innerHTML = '<div class="ug-stack">' + renderHealth(live) + renderCurve() + renderParams() + renderPositions() + '</div>';
  bindRefresh();
  bindChart();
}

function bindRefresh() {
  const btn = document.getElementById('m2a-refresh-btn');
  if (btn) btn.addEventListener('click', () => { apiCheckedAt = 0; refreshM2aPanel(); });
}

export function initM2aPanel() {
  refreshM2aPanel();
  setInterval(() => { if (!document.hidden) refreshM2aPanel(); }, 30000);
  setInterval(() => { if (!document.hidden && m2aData) renderStatusPill(); }, 4000);
}
