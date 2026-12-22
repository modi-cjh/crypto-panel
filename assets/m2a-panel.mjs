// M2a 24/7 只读影子策略面板 & 系统管控台（直连新加坡服务器 /m2a.json，零实盘下单）
const M2A_URL = 'https://139-180-146-42.sslip.io/m2a.json';

const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const fmtNum = (v, d = 2) => Number.isFinite(Number(v)) ? Number(v).toLocaleString('zh-CN', { minimumFractionDigits: d, maximumFractionDigits: d }) : '—';
const fmtPx = v => {
  const n = Number(v);
  if (!Number.isFinite(n)) return '—';
  const d = Math.abs(n) >= 100 ? 2 : Math.abs(n) >= 1 ? 4 : Math.abs(n) >= 0.01 ? 5 : 6;
  return n.toLocaleString('zh-CN', { minimumFractionDigits: d, maximumFractionDigits: d });
};
const fmtR = v => Number.isFinite(Number(v)) ? (Number(v) > 0 ? '+' : '') + fmtNum(v, 2) + 'R' : '—';
const fmtPct = v => Number.isFinite(Number(v)) ? (Number(v) > 0 ? '+' : '') + fmtNum(v, 2) + '%' : '—';
const tone = v => Number.isFinite(Number(v)) ? (Number(v) > 0 ? 'up' : Number(v) < 0 ? 'down' : '') : '';

let m2aData = null;
let m2aError = null;
let m2aBusy = false;
let lastLive = null;

export function getM2aData() { return m2aData; }

export async function refreshM2aPanel(liveSnap = null) {
  if (liveSnap) lastLive = liveSnap;
  if (m2aBusy) return m2aData;
  m2aBusy = true;
  try {
    const res = await fetch(M2A_URL, { cache: 'no-store' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const json = await res.json();
    if (json && json.error) throw new Error(json.error);
    m2aData = json;
    m2aError = null;
  } catch (err) {
    m2aError = (err && err.message) || '读取失败';
  } finally {
    m2aBusy = false;
    renderM2aViews(lastLive);
  }
  return m2aData;
}

export function renderM2aViews(liveSnap = null) {
  if (liveSnap) lastLive = liveSnap;
  renderHomeBanner(lastLive);
  renderControlPage(lastLive);
}

function renderHomeBanner(live) {
  const el = document.getElementById('m2a-home-banner');
  if (!el) return;
  const paused = live ? (live.paused || (live.master_switch && live.master_switch.master === 'off')) : true;
  const d = m2aData;
  const netR = d && d.summary ? d.summary.net_r : null;
  const openCnt = d && d.summary ? d.summary.open_count : '—';
  const macro = (d && d.btc_macro_text) || (m2aError ? '读取异常' : '读取中…');
  const statusPill = paused
    ? '<span class="m2a-pill m2a-pill-pause">实盘自动开单已暂停（暂不开单）</span>'
    : '<span class="m2a-pill m2a-pill-warn">实盘总开关：开启</span>';
  const shadowPill = '<span class="m2a-pill m2a-pill-shadow">M2a · 24/7 新加坡影子运行中（零实盘下单）</span>';
  const hb = d && d.heartbeat_utc7 ? ' · 心跳：' + esc(d.heartbeat_utc7) : '';
  el.innerHTML =
    '<div class="m2a-banner-left">' +
      '<div class="m2a-banner-pills">' + statusPill + shadowPill + '</div>' +
      '<p class="m2a-banner-meta">BTC 大周期：<b>' + esc(macro) + '</b> · 影子持仓：<b>' + esc(openCnt) + ' / 6</b> · 影子净值：<b class="' + tone(netR) + '">' + fmtR(netR) + '</b>' + hb + '</p>' +
    '</div>' +
    '<a class="m2a-banner-cta" href="#/control">进入系统管控 →</a>';
}

function renderControlPage(live) {
  const root = document.getElementById('control-root');
  if (!root) return;
  const d = m2aData;
  const paused = live ? (live.paused || (live.master_switch && live.master_switch.master === 'off')) : true;
  const manualPos = ((live && live.positions) || []).filter(p => p.ours === false);
  const manualDesc = manualPos.length
    ? manualPos.map(p => String(p.inst || '').replace('-USDT-SWAP', '') + ' ' + (p.side === 'long' ? '多' : '空')).join('、')
    : '无手动仓位';

  if (!d && m2aError) {
    root.innerHTML = '<p class="alert">暂时无法读取新加坡服务器 M2a 影子数据（' + esc(m2aError) + '），请稍后点击刷新。</p>';
    return;
  }
  if (!d) {
    root.innerHTML = '<p class="muted">正在从新加坡服务器加载 M2a 影子策略与系统管控状态…</p>';
    return;
  }

  const s = d.summary || {};
  const macroTone = d.btc_macro === 1 ? 'up' : d.btc_macro === -1 ? 'down' : '';
  const posRows = (d.positions || []).length
    ? d.positions.map(p =>
      '<tr>' +
        '<td><b>' + esc(p.coin) + '</b></td>' +
        '<td><span class="m2a-side ' + (p.side === 1 ? 'up' : 'down') + '">' + esc(p.direction) + '</span></td>' +
        '<td class="num">' + fmtPx(p.entry) + '</td>' +
        '<td class="num">' + fmtPx(p.mark) + '</td>' +
        '<td class="num ' + tone(p.upl_r) + '"><b>' + fmtR(p.upl_r) + '</b><small class="m2a-sub">' + fmtPct(p.upl_pct) + '</small></td>' +
        '<td class="num">' + fmtPx(p.stop) + (p.trailed ? '<span class="m2a-tag">已移动</span>' : '') + '</td>' +
        '<td class="num muted">' + fmtPx(p.init_stop) + '（' + fmtNum(p.stop_pct, 2) + '%）</td>' +
        '<td class="muted">' + esc(p.entry_utc7 || '—') + '</td>' +
      '</tr>'
    ).join('')
    : '<tr><td colspan="8" class="muted" style="text-align:center;padding:18px;">当前无 M2a 影子持仓，等待符合条件的 15m 突破信号</td></tr>';

  const tradeRows = (d.closed_trades || []).length
    ? d.closed_trades.map(t =>
      '<tr>' +
        '<td><b>' + esc(t.coin) + '</b></td>' +
        '<td><span class="m2a-side ' + (t.side === 1 ? 'up' : 'down') + '">' + esc(t.direction) + '</span></td>' +
        '<td class="num">' + fmtPx(t.entry) + '</td>' +
        '<td class="num">' + fmtPx(t.exit) + '</td>' +
        '<td class="num ' + tone(t.net_r) + '"><b>' + fmtR(t.net_r) + '</b></td>' +
        '<td class="muted">' + esc(t.via || '—') + '</td>' +
        '<td class="muted">' + esc(t.exit_utc7 || '—') + '</td>' +
      '</tr>'
    ).join('')
    : '<tr><td colspan="7" class="muted" style="text-align:center;padding:14px;">暂无已平仓影子记录</td></tr>';

  const judgeRows = (d.recent_judges || []).length
    ? d.recent_judges.map(j => {
        const opened = (j.opened || []).length ? '<span class="m2a-pill m2a-pill-shadow">新开：' + esc(j.opened.join('、')) + '</span>' : '';
        const rej = (j.rejected || []).slice(0, 4).map(r => '<span class="m2a-rej">' + esc(r.coin) + esc(r.direction) + '：' + esc(r.reason) + '</span>').join('');
        return '<div class="m2a-judge-row">' +
          '<div class="m2a-judge-head"><b>' + esc(j.bar_close_utc7) + '</b><span class="muted">BTC：' + esc(j.btc_macro_text || '—') + '</span>' + opened + '</div>' +
          '<div class="m2a-judge-body">' + (rej || '<span class="muted">' + esc(j.note || '无新信号') + '</span>') + '</div>' +
        '</div>';
      }).join('')
    : '<p class="muted">暂无 15 分钟收盘判断记录</p>';

  const rulesHtml = (d.rules || []).map(r => '<li>' + esc(r) + '</li>').join('');
  const coinsHtml = (d.universe || []).map(c => '<span class="m2a-coin-chip">' + esc(c) + '</span>').join('');

  root.innerHTML =
    '<section class="m2a-card m2a-guard-card">' +
      '<div class="m2a-card-head">' +
        '<div><span class="eyebrow">系统安全与执行管控</span><h2>当前运行模式：实盘暂不开单 · M2a 24/7 只读影子观察</h2></div>' +
        '<button id="m2a-refresh-btn" class="pill" type="button">立即刷新</button>' +
      '</div>' +
      '<div class="m2a-status-grid">' +
        '<div class="m2a-stat"><small>实盘自动开单</small><strong class="' + (paused ? 'm2a-pause-txt' : 'up') + '">' + (paused ? '已暂停（暂不开单）' : '总开关开启') + '</strong><span>旧 8 策略每小时定时器已停用；右上角总开关可统一管控</span></div>' +
        '<div class="m2a-stat"><small>手动仓位保护</small><strong>受保护 · 不触碰</strong><span>当前手动仓：' + esc(manualDesc) + '</span></div>' +
        '<div class="m2a-stat"><small>新策略引擎（M2a）</small><strong class="up">24/7 只读影子运行中</strong><span>部署于新加坡服务器 okx-live-sg · 无 API 密钥 · 零实盘下单</span></div>' +
        '<div class="m2a-stat"><small>BTC 大周期过滤</small><strong class="' + macroTone + '">' + esc(d.btc_macro_text) + '</strong><span>现价 ' + fmtPx(d.btc_price) + ' · 72h EMA ' + fmtPx(d.btc_ema72h) + ' · 168h EMA ' + fmtPx(d.btc_ema168h) + '</span></div>' +
      '</div>' +
      '<p class="m2a-note">运行节奏：' + esc(d.cadence) + '。最近收盘判断：' + esc(d.last_closed_bar_close_utc7 || '—') + ' · 服务心跳：' + esc(d.heartbeat_utc7 || '—') + ' · 起始时间：' + esc(d.started_at_utc7 || '—') + '。</p>' +
    '</section>' +
    '<section class="m2a-card">' +
      '<div class="m2a-card-head"><div><span class="eyebrow">M2a 影子绩效（按 1R 单笔风险计）</span><h2>影子组合总览</h2></div><span class="muted">仅模拟统计，不消耗实盘资金</span></div>' +
      '<div class="m2a-kpi-grid">' +
        '<div class="m2a-kpi"><small>影子净值（已实现 + 浮盈）</small><strong class="' + tone(s.net_r) + '">' + fmtR(s.net_r) + '</strong></div>' +
        '<div class="m2a-kpi"><small>已实现收益</small><strong class="' + tone(s.realized_r) + '">' + fmtR(s.realized_r) + '</strong></div>' +
        '<div class="m2a-kpi"><small>当前持仓浮盈</small><strong class="' + tone(s.unrealized_r) + '">' + fmtR(s.unrealized_r) + '</strong></div>' +
        '<div class="m2a-kpi"><small>影子持仓数（多/空）</small><strong>' + esc(s.open_count ?? 0) + ' / ' + esc(s.max_total ?? 6) + '</strong><span class="muted">多 ' + esc(s.long_count ?? 0) + ' · 空 ' + esc(s.short_count ?? 0) + '（同向限 ' + esc(s.max_same_side ?? 4) + '）</span></div>' +
        '<div class="m2a-kpi"><small>已平仓笔数（胜/负）</small><strong>' + esc(s.closed_count ?? 0) + ' 笔</strong><span class="muted">胜 ' + esc(s.win_count ?? 0) + ' · 负 ' + esc(s.loss_count ?? 0) + '</span></div>' +
      '</div>' +
    '</section>' +
    '<section class="m2a-card">' +
      '<div class="m2a-card-head"><div><span class="eyebrow">实时持仓监控（30 秒轮询止损）</span><h2>M2a 当前影子持仓</h2></div></div>' +
      '<div class="m2a-table-wrap"><table class="m2a-table"><thead><tr><th>币种</th><th>方向</th><th class="num">开仓价</th><th class="num">最新价</th><th class="num">浮盈（R / %）</th><th class="num">当前止损</th><th class="num">初始止损（距离）</th><th>开仓时间</th></tr></thead><tbody>' + posRows + '</tbody></table></div>' +
    '</section>' +
    '<div class="m2a-two-col">' +
      '<section class="m2a-card"><div class="m2a-card-head"><div><span class="eyebrow">历史成交</span><h2>已平仓影子交易</h2></div></div><div class="m2a-table-wrap"><table class="m2a-table"><thead><tr><th>币种</th><th>方向</th><th class="num">开仓价</th><th class="num">平仓价</th><th class="num">净收益</th><th>触发方式</th><th>平仓时间</th></tr></thead><tbody>' + tradeRows + '</tbody></table></div></section>' +
      '<section class="m2a-card"><div class="m2a-card-head"><div><span class="eyebrow">15 分钟收盘日志</span><h2>最近策略判断</h2></div></div><div class="m2a-judges">' + judgeRows + '</div></section>' +
    '</div>' +
    '<section class="m2a-card"><div class="m2a-card-head"><div><span class="eyebrow">策略说明</span><h2>M2a 规则与 18 币监控池</h2></div></div><ul class="m2a-rules">' + rulesHtml + '</ul><div class="m2a-coins">' + coinsHtml + '</div></section>';

  const btn = document.getElementById('m2a-refresh-btn');
  if (btn) btn.addEventListener('click', () => refreshM2aPanel());
}

export function initM2aPanel() {
  refreshM2aPanel();
  setInterval(() => { if (!document.hidden) refreshM2aPanel(); }, 30000);
}
