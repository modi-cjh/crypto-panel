// 实盘资金曲线（#live-curve）：lightweight-charts 面积图，十字光标 + 悬浮提示（UTC+7 时间、权益、相对起点变化）。
// 数据来自 /live.json 的 snapshot.history（服务器只读接口持续记录的真实账户权益）。库不可用时返回 false，由调用方退回 SVG。
const TZ = 'Asia/Bangkok';   // UTC+7
const fmtTime = new Intl.DateTimeFormat('zh-CN', { timeZone: TZ, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
const fmtTick = new Intl.DateTimeFormat('zh-CN', { timeZone: TZ, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
const fmtNum = v => Number(v).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const signed = v => `${v > 0 ? '+' : v < 0 ? '−' : ''}${fmtNum(Math.abs(v))}`;

let state = null;

function cssVar(name, fallback) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}
function dark() {
  const t = document.documentElement.getAttribute('data-theme');
  return t ? t === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches;
}
function palette(up) {
  const line = up ? cssVar('--green-fill', '#16a35e') : cssVar('--red-fill', '#e5384b');
  return {
    line,
    text: cssVar('--muted', dark() ? '#9097a3' : '#565d6b'),
    grid: dark() ? 'rgba(255,255,255,.06)' : 'rgba(15,23,42,.06)',
    border: dark() ? 'rgba(255,255,255,.10)' : 'rgba(15,23,42,.10)',
    cross: dark() ? 'rgba(255,255,255,.35)' : 'rgba(15,23,42,.30)',
    panel: cssVar('--panel', dark() ? '#111215' : '#ffffff'),
  };
}
function rgba(color, a) {
  const c = color.trim();
  let m = c.match(/^#([0-9a-f]{6})$/i);
  if (m) { const n = parseInt(m[1], 16); return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`; }
  m = c.match(/^#([0-9a-f]{3})$/i);
  if (m) { const [r, g, b] = m[1].split('').map(x => parseInt(x + x, 16)); return `rgba(${r},${g},${b},${a})`; }
  m = c.match(/rgba?\(([^)]+)\)/);
  if (m) { const [r, g, b] = m[1].split(',').map(s => s.trim()); return `rgba(${r},${g},${b},${a})`; }
  return c;
}

// [[ms, equity], ...] -> lightweight-charts data (seconds, strictly ascending, unique; equity > 0 only)
export function curvePoints(history) {
  const byT = new Map();
  for (const p of history || []) {
    if (!Array.isArray(p)) continue;
    const t = Number(p[0]), e = Number(p[1]);
    if (!Number.isFinite(t) || !Number.isFinite(e) || e <= 0) continue;
    byT.set(Math.floor(t / 1000), e);
  }
  return [...byT.entries()].sort((a, b) => a[0] - b[0]).map(([time, value]) => ({ time, value }));
}

function applyTheme() {
  if (!state) return;
  const up = state.data.length < 2 || state.data.at(-1).value >= state.data[0].value;
  const p = palette(up);
  state.chart.applyOptions({
    layout: { background: { type: 'solid', color: 'rgba(0,0,0,0)' }, textColor: p.text },
    grid: { vertLines: { color: p.grid }, horzLines: { color: p.grid } },
    rightPriceScale: { borderColor: p.border },
    timeScale: { borderColor: p.border },
    crosshair: { vertLine: { color: p.cross, labelBackgroundColor: p.line }, horzLine: { color: p.cross, labelBackgroundColor: p.line } },
  });
  state.series.applyOptions({ lineColor: p.line, topColor: rgba(p.line, dark() ? .34 : .26), bottomColor: rgba(p.line, 0), crosshairMarkerBorderColor: p.panel });
  state.tip.style.setProperty('--eq-tip-bg', p.panel);
}

function build(box) {
  box.replaceChildren();
  box.__html = undefined;
  box.classList.add('eq-curve');
  const plot = document.createElement('div');
  plot.className = 'eq-curve-plot';
  const tip = document.createElement('div');
  tip.className = 'eq-curve-tip';
  tip.hidden = true;
  const foot = document.createElement('div');
  foot.className = 'eq-curve-foot';
  box.append(plot, tip, foot);
  const chart = LightweightCharts.createChart(plot, {
    width: plot.clientWidth, height: plot.clientHeight,
    layout: { background: { type: 'solid', color: 'rgba(0,0,0,0)' }, fontSize: 11, fontFamily: 'JetBrains Mono, ui-monospace, monospace' },
    rightPriceScale: { scaleMargins: { top: .14, bottom: .10 }, minimumWidth: 64 },
    timeScale: { timeVisible: true, secondsVisible: false, rightOffset: 2, fixLeftEdge: true, fixRightEdge: true,
      tickMarkFormatter: t => fmtTick.format(new Date(Number(t) * 1000)) },
    localization: { locale: 'zh-CN', priceFormatter: v => fmtNum(v), timeFormatter: t => fmtTime.format(new Date(Number(t) * 1000)) },
    crosshair: { mode: LightweightCharts.CrosshairMode.Magnet },
    handleScroll: { vertTouchDrag: false, mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true },
    handleScale: { axisPressedMouseMove: true, mouseWheel: true, pinch: true },
  });
  const series = chart.addAreaSeries({ lineWidth: 2, priceLineVisible: false, lastValueVisible: true, crosshairMarkerRadius: 4,
    priceFormat: { type: 'price', precision: 2, minMove: .01 } });
  const ro = new ResizeObserver(() => chart.applyOptions({ width: plot.clientWidth, height: plot.clientHeight }));
  ro.observe(plot);
  state = { box, plot, tip, foot, chart, series, ro, data: [], key: '' };
  chart.subscribeCrosshairMove(param => {
    if (!state) return;
    const d = param && param.time != null ? param.seriesData.get(series) : null;
    if (!d || !param.point) { tip.hidden = true; return; }
    const value = d.value ?? d.close;
    const start = state.data[0]?.value;
    const delta = Number.isFinite(start) ? value - start : null;
    const pct = delta != null && start > 0 ? delta / start * 100 : null;
    tip.innerHTML = `<b>${fmtNum(value)} <small>USDT</small></b><span>${fmtTime.format(new Date(Number(param.time) * 1000))} UTC+7</span>` +
      (delta != null ? `<span class="${delta >= 0 ? 'up' : 'down'}">较起点 ${signed(delta)}${pct != null ? ` (${signed(pct)}%)` : ''}</span>` : '');
    tip.hidden = false;
    const w = tip.offsetWidth, h = tip.offsetHeight, pw = plot.clientWidth;
    let x = param.point.x + 14; if (x + w > pw - 4) x = param.point.x - w - 14;
    let y = param.point.y - h - 12; if (y < 4) y = param.point.y + 14;
    tip.style.transform = `translate(${Math.max(4, x)}px, ${Math.max(4, y)}px)`;
  });
  const mo = new MutationObserver(applyTheme);
  mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  matchMedia('(prefers-color-scheme: dark)').addEventListener?.('change', applyTheme);
}

export function renderEquityCurve(box, snapshot) {
  if (!box || !globalThis.LightweightCharts) return false;
  const data = curvePoints(snapshot?.history);
  if (data.length < 2) return false;
  if (!state || state.box !== box || !box.contains(state.plot)) build(box);
  const key = `${data.length}:${data[0].time}:${data.at(-1).time}:${data.at(-1).value}`;
  if (key !== state.key) {
    const first = !state.data.length;
    state.data = data;
    state.series.setData(data);
    if (first) state.chart.timeScale().fitContent();
    state.key = key;
    applyTheme();
    const a = data[0], b = data.at(-1), dlt = b.value - a.value;
    state.foot.innerHTML = `<span>${fmtTime.format(new Date(a.time * 1000))} → ${fmtTime.format(new Date(b.time * 1000))} UTC+7 · ${data.length} 个真实权益点</span>` +
      `<span class="${dlt >= 0 ? 'up' : 'down'}">区间 ${signed(dlt)} USDT（${signed(dlt / a.value * 100)}%，含资金转入转出）</span>`;
  }
  return true;
}
