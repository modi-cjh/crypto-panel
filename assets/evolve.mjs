// 策略进化 page: renders paper-data/evolve/dashboard.json written by tools/evolve/run.py. Pure functions (unit-tested).
export const EVOLVE_URL = 'https://raw.githubusercontent.com/modi-cjh/crypto-panel/paper-data/evolve/dashboard.json';
// Schema 2 keeps lineage nodes slim; genes, summary and curves of every node are in nodes.json, loaded when a node is opened.
export const EVOLVE_NODES_URL = 'https://raw.githubusercontent.com/modi-cjh/crypto-panel/paper-data/evolve/nodes.json';
export const SPECIES_COLORS = { momentum: '#5baaff', mean_revert: '#b58aff', vol_breakout: '#ffc36e', trend: '#4fdfb0', vol_surge: '#f783b7', rel_strength: '#58d9ed' };
const SPECIES_ORDER = ['momentum', 'mean_revert', 'vol_breakout', 'trend', 'vol_surge', 'rel_strength'];
const finite = Number.isFinite;
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const fmt = (v, d = 2) => finite(v) ? v.toLocaleString('zh-CN', { minimumFractionDigits: d, maximumFractionDigits: d }) : '—';
const signed = (v, d = 2) => finite(v) ? (v > 0 ? '+' : '') + fmt(v, d) : '—';
const tone = v => finite(v) ? v >= 0 ? 'up' : 'down' : '';
const clock = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Bangkok', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
const clockPP = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Phnom_Penh', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
const day = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Bangkok', year: 'numeric', month: '2-digit', day: '2-digit' });
const time = t => finite(typeof t === 'number' ? t : Date.parse(t)) ? clock.format(typeof t === 'number' ? t : Date.parse(t)) : '—';
export const PAPER_STALE_MS = 5 * 3600 * 1000;
export const PAPER_CRON_MINUTE = 17;
export const PAPER_CRON_HOUR_STEP = 4;
export function nextPaperUpdate(now = Date.now()) {
  const d = new Date(now);
  const hour = Math.floor(d.getUTCHours() / PAPER_CRON_HOUR_STEP) * PAPER_CRON_HOUR_STEP;
  let cand = Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate(), hour, PAPER_CRON_MINUTE, 0, 0);
  if (cand <= now) cand = Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate(), hour + PAPER_CRON_HOUR_STEP, PAPER_CRON_MINUTE, 0, 0);
  return cand;
}
export function updateSchedule(updatedAt, now = Date.now()) {
  const last = typeof updatedAt === 'number' ? updatedAt : Date.parse(updatedAt);
  const next = nextPaperUpdate(now);
  const stale = Number.isFinite(last) && now - last > PAPER_STALE_MS;
  const fmt = ts => Number.isFinite(ts) ? clockPP.format(ts) : '—';
  const age = Number.isFinite(last) ? Math.max(0, now - last) : NaN;
  let ago = '待下次更新';
  if (Number.isFinite(age)) {
    const h = Math.floor(age / 3600000), m = Math.floor((age % 3600000) / 60000);
    ago = h >= 1 ? `${h} 小时前` : m >= 1 ? `${m} 分钟前` : '刚刚';
  }
  return { last, next, stale, ago, lastText: fmt(last), nextText: fmt(next),
    line: Number.isFinite(last) ? `上次更新 ${fmt(last)} · 下次更新 ${fmt(next)}（金边时间）` : '待下次更新',
    pill: Number.isFinite(last) ? `● ${ago}更新` : '● 等待更新',
    warn: stale ? '已超过 5 小时没有更新，定时任务可能延迟。' : '' };
}
export function entryGateView(node) {
  const g = node?.entry_gate;
  if (!g) return { pending: true, oos: '待下次更新', streak: '待下次更新', dd: '待下次更新', passed: null, reasons: [], cls: 'pending' };
  const need = g.streak_needed ?? 5, lim = g.max_dd_limit ?? 30;
  const ddVal = finite(g.max_dd) ? Number(g.max_dd) : null;
  return { pending: false, oos: g.oos_ok ? '通过' : '未通过', streak: `守擂 ${g.streak ?? 0}/${need} 代`,
    dd: `最大回撤 ${ddVal == null ? '—' : ddVal.toFixed(1)}%（≤${lim}%）`, passed: !!g.passed, reasons: g.reasons || [],
    oosOk: !!g.oos_ok, streakOk: (g.streak ?? 0) >= need, ddOk: ddVal != null && ddVal <= lim, cls: g.passed ? 'pass' : 'fail' };
}
export function entryGateMarkup(node) {
  const v = entryGateView(node);
  if (v.pending) return '<div class="evo-gate pending">上场门槛 · 待下次更新</div>';
  const reason = !v.passed && v.reasons.length ? `<p class="evo-gate-reason down">${v.reasons.map(esc).join('；')}</p>` : '';
  return `<div class="evo-gate ${v.cls}"><span class="${v.oosOk ? 'up' : 'down'}">样本外 ${esc(v.oos)}</span>` +
    `<span class="${v.streakOk ? 'up' : 'down'}">${esc(v.streak)}</span>` +
    `<span class="${v.ddOk ? 'up' : 'down'}">${esc(v.dd)}</span>${reason}</div>`;
}
export function evolveIntroMarkup(d) {
  if (!d) return '<p class="skeleton" role="status">数据加载中</p>';
  const c = d.champion, u = updateSchedule(d.updated_at);
  const ret = c?.test?.ret, dd = c?.entry_gate?.max_dd ?? c?.oos_dd ?? c?.test?.max_dd;
  return `<p>策略由程序自主进化；样本外与终审合格、连续守擂 5 代、回撤不超过 30% 的策略才会接入模拟盘。</p>` +
    `<p class="evo-kpis"><span>第 <b>${d.generation}</b> 代</span><span>冠军样本外 <b class="${tone(ret)}">${signed(ret, 1)}%</b></span><span>回撤 <b>${fmt(dd, 1)}%</b></span></p>` +
    `<p class="evo-updated${u.stale ? ' stale' : ''}">${esc(u.line)}${u.warn ? ` · <span class="down">${esc(u.warn)}</span>` : ''}</p>` +
    `<details class="evo-more"><summary>了解进化规则</summary><p>每一代先观察波动率，再通过选择、交叉和突变产生新策略；约 60% 数据训练、20% 样本外检验、最新 20% 终审。8 个席位组成冠军组合，每个席位各自累计守擂：同一策略连续 5 代留在组合且样本外合格、合并样本外窗口最大回撤 ≤ 30%，才允许开新仓并由 OKX 模拟盘跟单。未过关的成员已有持仓按止损 / 止盈 / 移动止损 / 反向信号走完，账户不会改用未过关的策略；若无人过关则持有现金。仅为模拟资金，不构成投资建议。</p></details>`;
}
const date = t => finite(Date.parse(t)) ? day.format(Date.parse(t)) : '—';
const coin = inst => String(inst).split('-')[0];
const GENE_NAMES = { species: '物种', direction: '方向', tf: '周期', trail: '移动止损（不再使用）', lookback: '回看窗口', vol_mult: '放量倍数', rs_th: '强弱阈值', threshold: '偏离阈值 σ', expand: '振幅倍数', fast: '快线 EMA', slow: '慢线 EMA',
  stop_atr: '止损 ×ATR', target_rr: '止盈 R', max_hold: '最长持有（不再使用）', risk: '单笔风险', leverage: '杠杆', vol_min: '波动下限', vol_max: '波动上限' };
const USED = { momentum: ['lookback'], mean_revert: ['lookback', 'threshold'], vol_breakout: ['expand'], trend: ['fast', 'slow'], vol_surge: ['lookback', 'vol_mult'], rel_strength: ['lookback', 'rs_th'] };
const TF_NAMES = { 0.25: '15 分钟', 1: '1 小时', 4: '4 小时', 24: '日线' };
const HOW = { seed: '初始随机', immigrant: '随机移民', crossover: '交叉', mutation: '突变', niche: '物种保护', migrant: '旧系统迁入' };
const REASON = { stop: '止损', target: '止盈', trailing_stop: '移动止损', reverse_signal: '反向信号平仓', time: '到期（旧规则）', switch: '换冠军平仓', liquidation: '强平', daily_halt: '日亏停手平仓', equity: '权益归零平仓', manual_user: '手动平仓' };
// Reserved short-timeframe seats (champion_rules.short_tf_seats); absent or 0 → no text, the old wording.
export const shortSeats = r => r?.short_tf_seats > 0 ? `，其中至少 ${r.short_tf_seats} 席留给 ${(r.short_tfs || [1, 4]).map(h => `${h} 小时`).join(' / ')}周期的合格策略（不足时其余照常补位，不增加席位）` : '';
const SWITCH_WHY = { unqualified: '原成员连续不合格', entry_gate: '原成员未过上场门槛', leader: '升为第一名（信号优先）', demoted: '不再是第一名', first: '补入空位', challenger: '挑战者接替', breakdown: '原成员样本外失守', carry: '沿用原冠军', balance: '方向配额调整', short_tf: '短周期保留席位' };
const DIRECTION = { both: '多空', long: '只做多', short: '只做空' };
// Team members (the paper-trading champions); older dashboards only have a single champion.
// Walk-forward segments of the training window (oldest first), shown under the metrics table.
const foldsLine = n => Array.isArray(n.train?.folds) && n.train.folds.length ? `<p class="muted evo-folds">训练期分 ${n.train.folds.length} 段（越近权重越大）：${n.train.folds.map(f => `<span class="${tone(f.ret)}">${signed(f.ret, 1)}%</span>`).join(' · ')}${n.origin ? ` · 来源 ${esc(n.origin)}` : ''}</p>` : n.origin ? `<p class="muted evo-folds">来源 ${esc(n.origin)}</p>` : '';
export const teamIds = d => (d.team && d.team.length ? d.team.map(m => m.id) : d.champion ? [d.champion.id] : []);

export function validEvolve(d) {
  return Boolean(d) && typeof d === 'object' && (d.schema === 1 || d.schema === 2) && finite(d.generation) && Array.isArray(d.nodes) && Array.isArray(d.history) &&
    d.nodes.every(n => n && typeof n.id === 'string' && SPECIES_ORDER.includes(n.species) && (n.genes || d.schema === 2) && n.train && n.test);
}
export function validNodeDetails(x) {
  return Boolean(x) && typeof x === 'object' && x.schema === 1 && finite(x.generation) && x.nodes && typeof x.nodes === 'object' &&
    Object.values(x.nodes).every(v => v && typeof v.genes === 'object' && v.genes);
}
// A node with its details merged in (slim lineage node + nodes.json entry); seated members already carry everything.
// A node is slim when it lacks genes (schema 2) or, with d.details set, lacks its summary (genes kept for older pages).
const isSlim = (d, n) => !n.genes || (Boolean(d.details) && n.summary === undefined);
export function fullNode(d, id, details) {
  const n = d.nodes.find(x => x.id === id) || (d.champion?.id === id ? d.champion : null);
  if (!n || !isSlim(d, n)) return n;
  const extra = details?.nodes?.[id];
  return extra ? { ...extra, ...n } : n;
}
export const needsDetails = (d, id, details) => { const n = fullNode(d, id, details); return Boolean(n && isSlim(d, n)); };
export const speciesName = (d, sp) => d?.species_names?.[sp] || sp;

// ---- evolution loop: observe → breed → test → out-of-sample gate → select → deploy
const PHASES = [['观察波动', '读取市场波动率，决定变异强度'], ['交叉 · 突变', '锦标赛选择父母，交叉与突变产生后代'], ['训练集回测', '前 60% 数据计算适应度（分段、涨跌行情分开看）'],
  ['样本外 + 终审', '之后 20% 样本外检验，最后 20% 终审：两段都过才算合格'], ['选择淘汰', '精英保留，其余被新一代取代'], ['部署冠军', '合格者中训练适应度最高的接管纸面交易']];
export function loopSVG(d) {
  const cx = 160, cy = 160, r = 112;
  const pts = PHASES.map((_, i) => { const a = -Math.PI / 2 + i * 2 * Math.PI / PHASES.length; return [cx + r * Math.cos(a), cy + r * Math.sin(a)]; });
  const v = d.volatility || {};
  return `<svg class="evo-loop" viewBox="0 0 320 320" role="img" aria-label="进化循环：${PHASES.map(p => p[0]).join('、')}">` +
    `<circle cx="${cx}" cy="${cy}" r="${r}" class="evo-ring"/><circle cx="${cx}" cy="${cy}" r="${r}" class="evo-ring-run"/>` +
    pts.map(([x, y], i) => `<g class="evo-phase"><circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="9"/><text x="${x.toFixed(1)}" y="${(y + (y > cy ? 25 : -15)).toFixed(1)}" text-anchor="middle">${PHASES[i][0]}</text><title>${PHASES[i][1]}</title></g>`).join('') +
    `<text x="${cx}" y="${cy - 22}" text-anchor="middle" class="evo-loop-cap">第</text><text x="${cx}" y="${cy + 14}" text-anchor="middle" class="evo-loop-gen">${d.generation}</text>` +
    `<text x="${cx}" y="${cy + 38}" text-anchor="middle" class="evo-loop-cap">代 · 波动${esc(v.label || '—')}</text></svg>`;
}

export function statsMarkup(d) {
  const h = d.history, last = h.at(-1), ref = h.length > 10 ? h.at(-11) : h[0];
  const delta = last && ref && ref.best ? (last.best - ref.best) / Math.abs(ref.best) * 100 : null;
  const v = d.volatility || {};
  return `<div class="history-metrics evo-stats">${[
    ['种群', `${d.stats.population}`], ['每代新生', `${d.stats.offspring}`], ['精英保留', `${d.stats.elites}`],
    ['累计出生', `${fmt(d.stats.born, 0)}`], ['累计淘汰', `${fmt(d.stats.killed, 0)}`], ['本代样本外合格', `${last ? last.qualified : '—'} / ${d.stats.population}`],
    ['最佳适应度', last ? fmt(last.best, 3) : '—'], ['近 10 代适应度变化', delta === null ? '—' : `${signed(delta, 1)}%`, tone(delta)],
    ['市场波动', `${esc(v.label || '—')} · ${fmt(v.market, 2)}×`], ['变异率', finite(v.mutation_rate) ? `${Math.round(v.mutation_rate * 100)}%` : '—'],
    ['物种分布', last?.species ? SPECIES_ORDER.map(sp => `${esc(speciesName(d, sp).slice(0, 2))} ${last.species[sp] ?? 0}`).join(' · ') : '—']]
    .map(([k, val, c = '']) => `<div><span>${k}</span><strong class="${c}">${val}</strong></div>`).join('')}</div>`;
}

// ---- fitness by generation: best and population mean
export function fitnessSVG(history) {
  if (!history.length) return '<p class="empty">等待第一代</p>';
  const W = 680, H = 220, L = 54, R = 12, T = 14, B = 30;
  const xs = history.map(r => r.gen), g0 = xs[0], g1 = Math.max(xs.at(-1), g0 + 1);
  const vals = history.flatMap(r => [r.best, r.mean]), lo = Math.min(0, ...vals), hi = Math.max(...vals, lo + .5);
  const x = g => L + (g - g0) / (g1 - g0) * (W - L - R), y = v => T + (hi - v) / (hi - lo) * (H - T - B);
  const line = k => history.map(r => `${x(r.gen).toFixed(1)},${y(r[k]).toFixed(1)}`).join(' ');
  const grid = [hi, (hi + lo) / 2, lo].map(v => `<line x1="${L}" x2="${W - R}" y1="${y(v).toFixed(1)}" y2="${y(v).toFixed(1)}" class="equity-grid"/><text x="${L - 6}" y="${(y(v) + 4).toFixed(1)}" text-anchor="end">${fmt(v, 2)}</text>`).join('');
  return `<svg viewBox="0 0 ${W} ${H}" class="evo-fitness" role="img" aria-label="每代最佳与平均适应度">${grid}` +
    `<polyline points="${line('mean')}" class="evo-mean"/><polyline points="${line('best')}" class="evo-best"/>` +
    `<text x="${L}" y="${H - 8}">第 ${g0} 代</text><text x="${W - R}" y="${H - 8}" text-anchor="end">第 ${history.at(-1).gen} 代</text></svg>` +
    `<div class="sim-legend"><span><i class="evo-test"></i>最佳</span><span><i style="background:#9aa4b2"></i>种群平均</span></div>`;
}

// ---- gene pool: x = generation born, y = species band (+ stable jitter), edges = parent → child
const hash = s => { let h = 2166136261; for (const c of s) h = Math.imul(h ^ c.charCodeAt(0), 16777619); return (h >>> 0) / 4294967295; };
export function graphLayout(d, W = 1000, H = 520) {
  // x: evenly spaced by the generations that have strategies (an old champion from generation 0 no longer stretches the
  // axis and pushes the recent generations into a thin strip on the right).
  const nodes = d.nodes, cols = [...new Set(nodes.map(n => n.born))].sort((a, b) => a - b);
  const col = Object.fromEntries(cols.map((g, i) => [g, cols.length > 1 ? i / (cols.length - 1) : .5]));
  const band = (H - 60) / SPECIES_ORDER.length, pos = {};
  const fits = nodes.map(n => n.fitness).sort((a, b) => a - b), rank = f => fits.length > 1 ? fits.indexOf(f) / (fits.length - 1) : .5;
  for (const n of nodes) {
    const b = SPECIES_ORDER.indexOf(n.species);
    pos[n.id] = { x: 50 + col[n.born] * (W - 90) + (hash(n.id + 'x') - .5) * Math.min(14, (W - 90) / Math.max(1, cols.length) * .6), y: 40 + b * band + 12 + hash(n.id) * (band - 24), r: 4 + rank(n.fitness) * 8 };
  }
  return pos;
}
export function graphSVG(d, selected) {
  const W = 1000, H = 520, pos = graphLayout(d, W, H), pop = new Set(d.population || []), hall = new Set(d.hall || []), champ = d.champion?.id, team = new Set(teamIds(d));
  const byId = Object.fromEntries(d.nodes.map(n => [n.id, n]));
  const edges = d.nodes.flatMap(n => n.parents.filter(p => pos[p]).map(p => {
    const a = pos[p], b = pos[n.id], hot = selected && (n.id === selected || p === selected);
    // data-born drives the replay; edges into living strategies ('flow') get a travelling spark drawn by evolve-fx.mjs.
    return `<line x1="${a.x.toFixed(1)}" y1="${a.y.toFixed(1)}" x2="${b.x.toFixed(1)}" y2="${b.y.toFixed(1)}" pathLength="100" data-born="${n.born}" class="evo-edge${hot ? ' hot' : ''}${n.how === 'crossover' ? ' cross' : ''}${pop.has(n.id) ? ' flow' : ''}"/>`;
  })).join('');
  const bands = SPECIES_ORDER.map((sp, i) => { const y = 40 + i * (H - 60) / SPECIES_ORDER.length;
    return `<text x="8" y="${(y + 14).toFixed(1)}" class="evo-band" fill="${SPECIES_COLORS[sp]}">${esc(speciesName(d, sp))} · ${d.nodes.filter(n => n.species === sp && pop.has(n.id)).length}</text>`; }).join('');
  const order = [...d.nodes].sort((a, b) => (pop.has(a.id) - pop.has(b.id)) || a.fitness - b.fitness);
  const dots = order.map(n => {
    const p = pos[n.id], cls = ['evo-node', pop.has(n.id) ? 'alive' : 'dead', n.qualified ? 'ok' : '', hall.has(n.id) ? 'hall' : '', n.id === champ ? 'champ' : '', team.has(n.id) ? 'team' : '', n.id === selected ? 'sel' : ''].filter(Boolean).join(' ');
    const label = `${speciesName(d, n.species)} ${n.id} · 第 ${n.born} 代 · 适应度 ${fmt(n.fitness, 2)} · 样本外 ${signed(n.test.ret, 1)}%${n.qualified ? ' · 合格' : ''}${pop.has(n.id) ? '' : ` · 第 ${n.died ?? '—'} 代淘汰`}`;
    return `<g class="${cls}" data-node="${esc(n.id)}" data-born="${n.born}"${n.died == null ? '' : ` data-died="${n.died}"`} tabindex="0" role="button" aria-label="${esc(label)}"><circle class="hit" cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${(p.r + 9).toFixed(1)}"/>` +
      `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${p.r.toFixed(1)}" fill="${SPECIES_COLORS[n.species]}"/>${team.has(n.id) ? `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${(p.r + 5).toFixed(1)}" class="${n.id === champ ? 'champ-ring' : 'team-ring'}"/>` : ''}<title>${esc(label)}</title></g>`;
  }).join('');
  const g0 = Math.min(...d.nodes.map(n => n.born)), g1 = Math.max(...d.nodes.map(n => n.born));
  return `<div class="evo-stage"><svg viewBox="0 0 ${W} ${H}" class="evo-graph" role="group" aria-label="基因池：每个点是一个策略，点击查看基因与回测">${bands}<g>${edges}</g><g>${dots}</g>` +
    `<text x="50" y="${H - 6}" class="evo-axis">第 ${g0} 代</text><text x="${W - 40}" y="${H - 6}" text-anchor="end" class="evo-axis">第 ${g1} 代 →</text>` +
    `<text x="${W - 16}" y="38" text-anchor="end" class="evo-gen-label" aria-hidden="true"></text></svg><canvas class="evo-fx" aria-hidden="true"></canvas></div>`;
}

// Generations to step through when replaying the gene pool (every generation that has a strategy in the archive).
export function replayGenerations(d) {
  return [...new Set(d.nodes.map(n => n.born))].sort((a, b) => a - b);
}
// Time to spend on each replayed generation: busy generations (many births) get longer, sparse ancestor-only
// generations flash by; the whole replay takes about `total` ms.
export function replayDelays(d, gens, total = 9000) {
  const count = {}; for (const n of d.nodes) count[n.born] = (count[n.born] || 0) + 1;
  const w = gens.map(g => 1 + (count[g] || 0) / 6), sum = w.reduce((a, b) => a + b, 0) || 1;
  return w.map(x => Math.max(180, Math.min(1200, Math.round(x / sum * total))));
}
// Replay state at generation g: which nodes / edges exist yet, which have been eliminated, which were just born.
export function replayState(el, g) {
  const born = Number(el.born), died = el.died === undefined || el.died === null ? null : Number(el.died);
  return { future: born > g, gone: died !== null && died <= g, newborn: born === g };
}

// ---- small equity curve: each series normalised to its own start (100 = break-even), x spread over its own span
export function miniCurve(curves) {
  const series = curves.filter(c => c.pts && c.pts.length > 1 && c.pts[0][1] > 0).map(c => ({ ...c, norm: c.pts.map(p => p[1] / c.pts[0][1] * 100) }));
  if (!series.length) return '<p class="empty">暂无曲线</p>';
  const W = 320, H = 110, all = series.flatMap(c => c.norm);
  let lo = Math.min(...all, 100), hi = Math.max(...all, 100);
  if (hi - lo < 1) { lo -= .5; hi += .5; }
  const y = v => (6 + (hi - v) / (hi - lo) * (H - 12)).toFixed(1);
  const paths = series.map(c => `<polyline points="${c.norm.map((v, i) => `${(6 + i / (c.norm.length - 1) * (W - 12)).toFixed(1)},${y(v)}`).join(' ')}" class="${c.cls}"/>`);
  return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" class="evo-mini" role="img" aria-label="${series.map(c => `${c.label} ${signed(c.norm.at(-1) - 100, 1)}%`).join('、')}">` +
    `<line x1="6" x2="${W - 6}" y1="${y(100)}" y2="${y(100)}" class="sim-base"/>${paths.join('')}</svg>`;
}

const metricRow = (label, m) => `<tr><th>${label}</th><td class="${tone(m.ret)}">${signed(m.ret, 2)}%</td><td>${fmt(m.max_dd, 2)}%</td><td>${m.trades}</td><td>${fmt(m.win_rate, 1)}%</td><td>${m.profit_factor == null ? '—' : fmt(m.profit_factor, 2)}</td></tr>`;

export function detailMarkup(d, id, details = null, detailsFailed = false) {
  const n = fullNode(d, id, details);
  if (!n) return '<p class="empty">点击基因池里的任意节点，查看它的基因与回测</p>';
  const pop = new Set(d.population || []), champ = d.champion?.id === n.id, seat = teamIds(d).indexOf(n.id);
  const trading = (d.paper?.members || []).some(m => m.id === n.id && m.trading !== false && entryGateView(n).passed !== false);
  const gated = entryGateView(n);
  const status = champ ? `<span class="pill okx-pill ${gated.passed ? 'up' : 'down'}">冠军组合领头 · ${gated.pending ? '待下次更新' : gated.passed && trading ? '纸面交易中' : '未接入模拟盘'}</span>` : seat >= 0 ? `<span class="pill okx-pill ${gated.passed ? 'up' : 'down'}">冠军组合成员 · ${gated.pending ? '待下次更新' : gated.passed && trading ? '纸面交易中' : '未接入模拟盘'}</span>` : pop.has(n.id) ? '<span class="pill">存活</span>' : `<span class="pill muted">第 ${n.died ?? '—'} 代淘汰</span>`;
  const hasFinal = !!n.final, share = d.data || {}, pct = x => Math.round(x * 100);
  const trainLabel = `训练集 ${pct(share.train_share ?? .7)}%`, testLabel = `样本外 ${hasFinal ? pct(share.test_share ?? .2) : 100 - pct(share.train_share ?? .7)}%`;
  const gate = !hasFinal ? (n.qualified ? '<span class="pill okx-pill up">样本外合格</span>' : '<span class="pill okx-pill down">样本外不合格</span>')
    : n.qualified ? '<span class="pill okx-pill up">样本外与终审都合格</span>' : n.test_ok ? '<span class="pill okx-pill down">样本外合格 · 终审不合格</span>' : '<span class="pill okx-pill down">样本外不合格</span>';
  const reg = n.train?.regimes, regLine = reg ? `<p class="muted evo-folds">训练期按行情分：上涨行情 <b class="${tone(reg.up)}">${signed(reg.up, 1)}%</b>（${reg.up_days} 天） · 下跌行情 <b class="${tone(reg.down)}">${signed(reg.down, 1)}%</b>（${reg.down_days} 天）${Math.min(reg.up_days, reg.down_days) >= 20 && Math.min(reg.up, reg.down) <= 0 ? ' · 只在一种行情赚钱，适应度减半' : ''}</p>` : '';
  const used = new Set(['species', 'direction', 'tf', 'trail', 'stop_atr', 'target_rr', 'max_hold', 'risk', 'leverage', 'vol_min', 'vol_max', ...(USED[n.species] || [])]);
  const bounds = d.gene_bounds || {};
  const genes = Object.keys(GENE_NAMES).filter(k => n.genes && k in n.genes).map(k => {
    const v = n.genes[k], b = bounds[k];
    const shown = k === 'species' ? speciesName(d, v) : k === 'direction' ? DIRECTION[v] : k === 'tf' ? TF_NAMES[v] || esc(v) : k === 'trail' ? (v ? '是' : '否') : k === 'rs_th' ? `${fmt(v * 100, 1)}%` : k === 'risk' ? `${fmt(v * 100, 2)}%` : k === 'leverage' ? `${v}×` : k === 'target_rr' && !v ? '无（已改为 3R）' : esc(v);
    const bar = k !== 'trail' && Array.isArray(b) && b.length === 2 && finite(b[0]) ? `<i class="evo-gbar"><b style="width:${Math.max(2, Math.min(100, (v - b[0]) / (b[1] - b[0]) * 100)).toFixed(0)}%"></b></i>` : '';
    return `<tr class="${used.has(k) ? '' : 'inert'}"><th>${GENE_NAMES[k]}</th><td>${shown}</td><td>${bar}</td></tr>`;
  }).join('');
  const parents = n.parents.length ? n.parents.map(p => d.nodes.some(x => x.id === p) ? `<button type="button" class="pill" data-node="${esc(p)}">${esc(p)}</button>` : `<span class="pill muted">${esc(p)}</span>`).join(' ') : '无（随机生成）';
  const curves = [{ pts: n.train_curve, cls: 'evo-train', label: '训练集' }, { pts: n.test_curve, cls: 'evo-test', label: '样本外' }].filter(c => c.pts && c.pts.length);
  return `<div class="evo-detail-head"><h3><i class="evo-dot" style="background:${SPECIES_COLORS[n.species]}"></i>${esc(speciesName(d, n.species))} · ${esc(n.id)}</h3>${status}${gate}</div>` + entryGateMarkup(n) +
    `<p class="evo-summary">${esc(n.summary || '')}</p>` +
    `<p class="muted evo-origin">第 ${n.born} 代出生 · ${HOW[n.how] || esc(n.how)} · 父代 ${parents} · 训练适应度 <b>${fmt(n.fitness, 3)}</b></p>` +
    `<div class="table-scroll"><table class="evo-metrics"><thead><tr><th></th><th>收益</th><th>最大回撤</th><th>交易次数</th><th>胜率</th><th>盈亏比</th></tr></thead><tbody>${metricRow(trainLabel, n.train)}${metricRow(testLabel, n.test)}${hasFinal ? metricRow(`终审 ${100 - pct(share.train_share ?? .6) - pct(share.test_share ?? .2)}%`, n.final) : ''}</tbody></table></div>` + foldsLine(n) + regLine +
    (!isSlim(d, n) ? `${miniCurve(curves)}<div class="sim-legend">${curves.map(c => `<span><i class="${c.cls}"></i>${c.label}</span>`).join('')}</div>` +
      `<h4>基因</h4><table class="evo-genes"><tbody>${genes}</tbody></table><p class="muted evo-note">灰色基因当前物种用不到，但会遗传给后代。</p>`
      : `<p class="muted evo-loading" role="status">${detailsFailed ? '基因与回测曲线暂时读取失败，稍后自动重试' : '正在读取基因与回测曲线…'}</p>`);
}

const curveRange = pts => { if (!pts || pts.length < 2) return ''; const v = pts.map(x => x[1]);
  return `<p class="evo-curve-range muted"><span>${time(pts[0][0])}</span><span>最低 ${fmt(Math.min(...v))} · 最高 ${fmt(Math.max(...v))} · 现在 ${fmt(v.at(-1))}</span><span>${time(pts.at(-1)[0])}</span></p>`; };

// Published recent-trades lists and counts are the current shared account only.
// Legacy 5-slot trades (paper.legacy.trades, including 'switch' closes before the
// 2026-11-11T04:00Z conversion) stay out even if an older dashboard still mixed them in.
const SHARED_ACCOUNT_FROM = Date.parse('2026-11-11T04:00:00Z');
export function currentAccountTrades(p) {
  const trades = p?.trades || [];
  const from = p?.account_from;
  const fromTs = from == null || from === '' ? SHARED_ACCOUNT_FROM : (typeof from === 'number' ? from : Date.parse(from));
  if (!finite(fromTs)) return trades;
  return trades.filter(t => {
    const ts = typeof t.closed === 'number' ? t.closed : Date.parse(t.closed);
    return finite(ts) && ts > fromTs;
  });
}

export function paperMarkup(d) {
  const p = d.paper, c = d.champion;
    if (!p) return '<p class="empty">还没有样本外合格的策略，纸面交易等待冠军出现</p>';
  const who = x => x.champion ? ` <small class="muted">${esc(x.champion)}</small>` : '';
  const pos = (p.positions || []).map(x => `<li><span><b class="${x.side === 1 ? 'up' : 'down'}">${x.side === 1 ? '多' : '空'}</b> ${esc(coin(x.inst))} @ ${fmt(x.entry, 4)} · 止损 ${fmt(x.stop, 4)}${x.target ? ` · 止盈 ${fmt(x.target, 4)}` : ''}${finite(x.lever) ? ` · ${x.lever}x 全仓 · 保证金 ${fmt(x.margin)} U` : ''}${finite(x.funding) && x.funding ? ` · 资金费 ${signed(-x.funding, 2)} U` : ''}${x.boost ? ' · <b>第一名（信号优先）</b>' : ''}${x.winding ? ' · <b>已换下，持仓走完为止</b>' : ''}${who(x)}</span><time>${time(x.opened)}</time></li>`).join('');
  const pend = (p.pending || []).map(x => `<li><span><b class="${x.side === 1 ? 'up' : 'down'}">${x.side === 1 ? '多' : '空'}</b> ${esc(coin(x.inst))} · 下一根 K 线开盘成交${who(x)}</span></li>`).join('');
  const liveTrades = currentAccountTrades(p);
  const tradeRows = liveTrades.slice(0, 30).map(t => `<li><span><b class="${t.side === 1 ? 'up' : 'down'}">${t.side === 1 ? '多' : '空'}</b> ${esc(coin(t.inst))} · ${REASON[t.reason] || esc(t.reason)}${finite(t.lever) ? ` · ${t.lever}x` : ''}${t.reason === 'liquidation' ? ' · 全仓强平' : ''}${finite(t.funding) && t.funding ? ` · 资金费 ${signed(-t.funding, 2)}` : ''}${who(t)}</span><span class="${tone(t.pnl)}">${signed(t.pnl)} U</span><time>${time(t.closed)}</time></li>`);
  const fold = (rows, n, label) => rows.slice(0, n).join('') + (rows.length > n ? `</ul><details class="evo-more"><summary>${label}（还有 ${rows.length - n} 条）</summary><ul class="evo-list">${rows.slice(n).join('')}` : '');
  const trades = fold(tradeRows, 5, '更早的成交');
  const segRows = (p.segments || []).slice(0, 20).map(s => `<li><span>${Number.isInteger(s.slot) ? `席位 ${s.slot + 1} · ` : ''}${esc(s.champion)} · ${esc(speciesName(d, s.species))}${SWITCH_WHY[s.reason] ? ` · ${SWITCH_WHY[s.reason]}` : ''}</span><span>${time(s.from_ts)} 起${s.to_ts ? ` · ${time(s.to_ts)} 止` : ' · 当前'}</span></li>`);
  const segs = fold(segRows, 3, '更早的席位变动');
  const r = d.champion_rules, now = Date.parse(d.updated_at);
  const byId = Object.fromEntries((d.team || []).map(t => [t.id, t]));
  const members = (p.members || []).map(m => { const t = byId[m.id], since = typeof m.since === 'number' ? m.since : Date.parse(m.since), held = finite(since) ? (now - since) / 3600000 : null;
    const dir = t?.genes?.direction ? ` · <span class="${t.genes.direction === 'long' ? 'up' : t.genes.direction === 'short' ? 'down' : ''}">${DIRECTION[t.genes.direction] || esc(t.genes.direction)}</span>` : '';
    const result = finite(m.pnl) ? `贡献 <b class="${tone(m.pnl)}">${signed(m.pnl)} U</b>（占账户 ${signed(m.ret, 2)}%）` : `权益 ${fmt(m.equity)} · <b class="${tone(m.ret)}">${signed(m.ret, 2)}%</b>`;
    const gates = t ? `样本外 <b class="${tone(t.test.ret)}">${signed(t.test.ret, 1)}%</b>${t.final ? ` · 终审 <b class="${tone(t.final.ret)}">${signed(t.final.ret, 1)}%</b>` : ''}${t.qualified === false ? ' · <span class="down">不合格</span>' : ''}` : '';
    const gateNode = t || m;
    const gateCls = entryGateView(gateNode).cls;
    return `<li data-node="${esc(m.id)}" class="evo-member${gateCls === 'fail' ? ' gate-fail' : ''}${m.trading === false && !finite(m.effective_from) ? ' winding' : ''}" tabindex="0" role="button"><div class="evo-member-top"><span class="evo-rank${m.boost ? ' lead' : ''}">${m.rank === 1 ? (m.boost ? '第一名' : '领头') : `#${m.rank}`}</span>` +
      `<span class="evo-member-name"><i class="evo-dot" style="background:${SPECIES_COLORS[m.species]}"></i>${esc(m.id)} · ${esc(speciesName(d, m.species))}${dir}${m.boost ? ' · <b>第一名（信号优先）</b>' : ''}</span></div>` +
      `${entryGateMarkup(gateNode)}` +
      `<div class="evo-member-sub">${gates}</div><div class="evo-member-sub">${result} · 持仓 ${m.positions} · 任期 ${held === null ? '—' : held >= 48 ? fmt(held / 24, 1) + ' 天' : fmt(held, 1) + ' 小时'}${finite(m.effective_from) ? ` · <span class="muted">${time(m.effective_from)} 这根 K 线起生效</span>` : m.trading === false ? ' · <span class="down">未接入模拟盘</span>' : ''}</div></li>`; }).join('');
  const gb = d.gene_bounds || {};
  const riskBound = Array.isArray(gb.risk) && gb.risk.length === 2 ? gb.risk : [p.rules?.min_risk ?? .05, p.rules?.max_risk ?? .10];
  const levBound = Array.isArray(gb.leverage) && gb.leverage.length === 2 ? gb.leverage : [p.rules?.min_lever ?? 1, p.rules?.lever ?? 20];
  const riskLo = Math.round((riskBound[0] ?? .05) * 100), riskHi = Math.round((riskBound[1] ?? .10) * 100);
  const levLo = levBound[0] ?? 1, levHi = levBound[1] ?? 20;
  const maxRiskPct = Math.round((p.rules?.max_risk ?? riskHi / 100) * 100);
  const rules = r ? `<p class="muted evo-rules">样本外${d.final_gate ? '与终审都' : ''}合格的策略中训练适应度最高的 ${r.team_size || 5} 个组成冠军组合（同一物种最多 ${r.species_cap || 2} 个${r.direction_cap ? `，只做多、只做空各最多 ${r.direction_cap} 个` : ''}）${shortSeats(r)}，${p.mode === 'cross' ? '共用一个全仓账户：每笔仓位按整个账户的权益计算，保证金共用，同一个币全账户只持一个仓；当账户权益（现金加全部持仓浮盈，已扣手续费和资金费）低于合计维持保证金时，全部持仓按该根价格加手续费平仓（不做分层部分强平）。一笔亏损可能连累整个账户' : `各分 1/${r.team_size || 5} 资金独立交易`}。每个成员最短任期 ${r.min_tenure_hours >= 48 ? `${Math.round(r.min_tenure_hours / 24)} 天` : `${r.min_tenure_hours} 小时`}；期满后，连续 ${r.streak} 次样本外合格、训练适应度高出最弱成员 ${Math.round((r.margin - 1) * 100)}% 的挑战者替换它（每次运行最多换一个）；成员样本外亏损超过 ${-r.retain.min_ret}% 或回撤超过 ${r.retain.max_dd}% 时立即换下。未通过上场门槛（样本外或终审不合格，或合并样本外回撤超过 30%）的席位也可立即被合格挑战者替换，不受最短任期和连续 ${r.streak} 次合格的限制。被换下的成员不再开新仓，已有持仓不强平，按自己的止损 / 止盈 / 到期走完。OKX 模拟盘同一币种只跟排名靠前的成员。</p>${p.leader ? `<p class="muted evo-rules"><b>第一名（${esc(p.leader.id)}）信号优先</b>：按自己的风险基因 ${Math.round(p.leader.risk * 100)}%、杠杆基因 ${p.leader.leverage}× 开仓（若该笔止损会把账户权益打到合计维持保证金及以下则跳过），与其他成员同一套上限，计入同方向上限，也计入日亏停手。只有通过上场门槛（样本外与终审合格、连续守擂 5 代、回撤 ≤ 30%）的成员才能当第一名，不再合格立即取消；头衔在任期内不变，期满后有合格成员训练适应度明显更高才易主。所有席位（含第一名）每笔按风险基因 ${riskLo}%–${riskHi}%、杠杆基因 ${levLo}–${levHi}×，单笔风险（含主流币加倍）最多 ${maxRiskPct}%${p.mode === 'cross' ? '，同样按整个账户算' : ''}。</p>` : p.mode === 'cross' ? '<p class="muted evo-rules">暂无通过上场门槛的成员，已有持仓走完后持有现金。</p>' : ''}<p class="muted evo-rules">${p.mode === 'cross' ? `共享账户规则（纸面）：所有策略同一套出场——每笔开仓都带止损和止盈（止盈 = 入场价 ± 止盈基因 R × 止损距离，基因范围 1–6R，原来没有止盈的按 3R）；同一个币出现反方向信号就在该根收盘平仓（${p.rules?.reverse_close === 'team' ? '冠军组合任一成员的反向信号' : '只看开单策略自己的反向信号'}）；浮盈达到 ${p.rules?.trail?.start_r ?? 1} 倍止损距离后启用移动止损，止损跟随入场后最高价（空单为最低价）回撤 ${p.rules?.trail?.dist_r ?? 1} 倍止损距离，只朝有利方向移动${p.rules?.trail?.be_r != null ? `（浮盈达到 ${p.rules.trail.be_r} 倍时先移到保本）` : ''}；${p.rules?.same_bar_share ? '同一成员同一根 K 线发出的同向开仓合计只占一笔的风险；' : ''}${p.rules?.new_seat_h ? `上任不足 ${p.rules.new_seat_h} 小时的成员第一批开仓、以及离任中成员的开仓风险减半（可低于风险下限）；` : ''}不再有持仓时间上限；按合约面值整张下单（不足最小张数不开）；杠杆取基因（${levLo}–${levHi}×），再不超过该币在 OKX 的最高档（取不到时按 20×）；全仓强平：当账户权益（现金加全部持仓浮盈，已扣手续费和资金费）≤ 合计维持保证金（BTC/ETH/SOL/BNB/XRP/DOGE 为名义价值的 0.5%，其他币 2.5%）时，全部持仓按该根价格加手续费平仓，不做分层部分强平，因此单笔亏损可能连累整个账户；新开仓前假设它和全部已有持仓同时走到各自止损价（尚未平仓，按全部维持保证金计），扣掉所有止损成交的滑点和手续费后权益仍须高于合计维持保证金，否则跳过该笔；同一根 K 线内先按各币同时不利（触及止损的按止损价）检查强平，再止损、止盈，收盘先查强平，再更新移动止损、按反向信号平仓；跳空穿过破产价时现金记为 0，差额作为保险补偿单独记账；保证金不超过可用的 95%；${(p.price_off || []).length ? `模拟盘价格偏离真实行情超过 1% 的币暂不开新仓（现在 ${p.price_off.length} 个：${p.price_off.slice(0, 12).map(coin).join('、')}${p.price_off.length > 12 ? ' 等' : ''}）；` : ''}${p.rules?.major_factor > 1 ? `${(p.rules.majors || []).map(coin).join(' / ')} 这 ${(p.rules.majors || []).length} 个主流币每笔风险 ×${p.rules.major_factor}，但仍不超过 ${maxRiskPct}%；` : ''}同方向已有 10 个以上持仓时新开仓风险减半；${p.rules?.max_same_side ? `同方向（多或空）最多 ${p.rules.max_same_side} 个持仓（含第一名），满了不再开同向新仓，反方向与平仓不受影响；` : ''}${Number.isFinite(p.rules?.same_side_cap) ? `同方向合计风险（含第一名） ≤ ${Math.round(p.rules.same_side_cap * 100)}%；` : '同方向合计风险不设上限；'}当日亏损达 ${Math.round((p.rules?.daily_halt ?? .1) * 100)}% 时全部成员平仓并停手到次日${p.halted ? '（<b class="down">今日已停手</b>）' : ''}；每个资金费时间按名义价值（不是保证金）和真实费率从共享现金扣除，资金费本身也可能触发全仓强平。OKX 模拟盘跟单使用同一套风险/杠杆基因（${riskLo}%–${riskHi}%、${levLo}–${levHi}×）与同一套减半规则，全仓下单（mgnMode/tdMode = cross），杠杆不超过该币在 OKX 的最高档（取不到上限时按 20×）；若止损会把账户权益打到合计维持保证金及以下则跳过；${p.rules?.max_same_side ? `同方向最多 ${p.rules.max_same_side} 仓、` : ''}同方向合计风险${Number.isFinite(p.rules?.same_side_cap) ? ` ≤ ${Math.round(p.rules.same_side_cap * 100)}%` : '不设上限'}、日亏 ${Math.round((p.rules?.daily_halt ?? .25) * 100)}% 停手同样生效。` : `纸面交易按全仓合约规则计算：按合约面值整张下单（不足最小张数不开），杠杆取基因（最多 ${levHi}×），保证金不超过可用的 95%；当账户权益低于合计维持保证金时全部平仓；每个资金费时间按名义价值收付（无记录时按 0.01% / 8 小时）。`}</p>` : '';
  const pct = x => Math.round(x * 100);
  const digest = [`${(p.members || []).length} 个策略${p.mode === 'cross' ? '共用一个账户' : '各管一份资金'}`, p.leader ? `第一名风险 ${pct(p.leader.risk)}%、杠杆 ${p.leader.leverage}×` : '暂无第一名', `风险 ${riskLo}–${riskHi}% · 杠杆 ${levLo}–${levHi}× · 单笔最多 ${maxRiskPct}%`,
    p.rules?.major_factor > 1 ? `主流币 ×${p.rules.major_factor}` : null, p.rules ? `日亏 ${pct(p.rules.daily_halt)}% 停手` : null, (p.price_off || []).length ? `${p.price_off.length} 个币暂停开仓` : null,
    p.liquidations ? `全仓强平 ${p.liquidations} 次` : null, p.insurance > 0 ? `保险补偿 ${fmt(p.insurance, 2)} USDT` : null].filter(Boolean).join(' · ');
  const chal = (d.challengers || []).map(x => `<li><span>${esc(x.id)} · ${esc(speciesName(d, x.species))} · 适应度 ${fmt(x.fitness, 2)}</span><span>连续合格 <b>${x.streak}</b> / ${r ? r.streak : 3}</span></li>`).join('');
  return `<div class="history-metrics evo-stats">${[['纸面权益 USDT', fmt(p.equity)], ['收益', `${signed(p.ret, 2)}%`, tone(p.ret)], ['组合成员', `${(p.members || []).length}`], ['持仓', `${(p.positions || []).length}`], ['保证金占用', `${fmt((p.positions || []).reduce((a, x) => a + (finite(x.margin) ? x.margin : 0), 0))} U`], ['已平仓', `${liveTrades.length}`]]
      .map(([k, v, cl = '']) => `<div><span>${k}</span><strong class="${cl}">${v}</strong></div>`).join('')}</div>` +
    `${miniCurve([{ pts: p.curve, cls: 'evo-test', label: '纸面' }])}` + curveRange(p.curve) +
    (members ? `<h4>冠军组合</h4><ul class="evo-team">${members}</ul>` :
      c ? `<h4>当前冠军 · ${esc(c.id)}</h4><p class="evo-summary">${esc(c.summary)}</p>` : '<p class="empty">当前没有通过上场门槛的策略，模拟盘持有现金，等待下一位守擂满 5 代的冠军。</p>') +
    (rules ? `<details class="evo-more evo-rules-fold"><summary>规则：${digest}（点开看全文）</summary>${rules}</details>` : '') +
    `<h4>持仓</h4><ul class="evo-list">${pos + pend || '<li class="empty">空仓，等待组合成员的信号</li>'}</ul>` +
    `<h4>纸面成交</h4><ul class="evo-list">${trades || '<li class="empty">还没有平仓</li>'}</ul>` +
    `<h4>席位变动</h4><ul class="evo-list">${segs}</ul>` +
    (chal ? `<details class="evo-more"><summary>挑战者（${(d.challengers || []).length}）</summary><ul class="evo-list">${chal}</ul></details>` : '');
}

// 冠军组合 on the 策略进化 page: who is seated, their genes' gates and backtest — no paper-account numbers
// (equity, PnL, margin, positions, fills). The dashboard only shows the live account; paperMarkup stays for reference.
export function teamMarkup(d) {
  const p = d.paper || {}, r = d.champion_rules, c = d.champion, now = Date.parse(d.updated_at);
  const byId = Object.fromEntries((d.team || []).map(t => [t.id, t]));
  const seats = (p.members || []).length ? p.members : (d.team || []).map((t, i) => ({ id: t.id, species: t.species, since: t.since, rank: i + 1, boost: p.leader?.id === t.id }));
  const members = seats.map(m => { const t = byId[m.id] || {}, since = typeof m.since === 'number' ? m.since : Date.parse(m.since), held = finite(since) ? (now - since) / 3600000 : null;
    const g = t.genes || {}, dir = g.direction ? ` · <span class="${g.direction === 'long' ? 'up' : g.direction === 'short' ? 'down' : ''}">${DIRECTION[g.direction] || esc(g.direction)}</span>` : '';
    const gates = t.test ? `样本外 <b class="${tone(t.test.ret)}">${signed(t.test.ret, 1)}%</b>（回撤 ${fmt(t.test.max_dd, 1)}%）${t.final ? ` · 终审 <b class="${tone(t.final.ret)}">${signed(t.final.ret, 1)}%</b>` : ''}${t.qualified === false ? ' · <span class="down">不合格</span>' : ''}` : '';
    const genes = [finite(t.fitness) ? `训练适应度 ${fmt(t.fitness, 3)}` : null, TF_NAMES[g.tf] ? `${TF_NAMES[g.tf]}周期` : null, finite(g.risk) ? `风险基因 ${fmt(g.risk * 100, 1)}%` : null, finite(g.leverage) ? `杠杆基因 ${g.leverage}×` : null].filter(Boolean).join(' · ');
    const gateNode = Object.keys(t).length ? t : m;
    return `<li data-node="${esc(m.id)}" class="evo-member${entryGateView(gateNode).cls === 'fail' ? ' gate-fail' : ''}${m.trading === false && !finite(m.effective_from) ? ' winding' : ''}" tabindex="0" role="button"><div class="evo-member-top"><span class="evo-rank${m.boost ? ' lead' : ''}">${m.rank === 1 ? (m.boost ? '第一名' : '领头') : `#${m.rank}`}</span>` +
      `<span class="evo-member-name"><i class="evo-dot" style="background:${SPECIES_COLORS[m.species]}"></i>${esc(m.id)} · ${esc(speciesName(d, m.species))}${dir}${m.boost ? ' · <b>第一名（信号优先）</b>' : ''}</span></div>` +
      entryGateMarkup(gateNode) + `<div class="evo-member-sub">${gates}</div><div class="evo-member-sub">${genes}${genes ? ' · ' : ''}任期 ${held === null ? '—' : held >= 48 ? fmt(held / 24, 1) + ' 天' : fmt(held, 1) + ' 小时'}</div></li>`; }).join('');
  const rules = r ? `<p class="muted evo-rules">样本外${d.final_gate ? '与终审都' : ''}合格的策略中训练适应度最高的 ${r.team_size || 8} 个组成冠军组合（同一物种最多 ${r.species_cap || 2} 个${r.direction_cap ? `，只做多、只做空各最多 ${r.direction_cap} 个` : ''}）${shortSeats(r)}。每个成员最短任期 ${r.min_tenure_hours >= 48 ? `${Math.round(r.min_tenure_hours / 24)} 天` : `${r.min_tenure_hours} 小时`}；期满后，连续 ${r.streak} 次样本外合格、训练适应度高出最弱成员 ${Math.round((r.margin - 1) * 100)}% 的挑战者替换它（每次运行最多换一个）；成员样本外亏损超过 ${-r.retain.min_ret}% 或回撤超过 ${r.retain.max_dd}% 时立即换下。只有通过上场门槛（样本外与终审合格、连续守擂 5 代、回撤 ≤ 30%）的成员才会发出交易信号，第一名信号优先。</p>` : '';
  const segRows = (p.segments || []).slice(0, 20).map(s => `<li><span>${Number.isInteger(s.slot) ? `席位 ${s.slot + 1} · ` : ''}${esc(s.champion)} · ${esc(speciesName(d, s.species))}${SWITCH_WHY[s.reason] ? ` · ${SWITCH_WHY[s.reason]}` : ''}</span><span>${time(s.from_ts)} 起${s.to_ts ? ` · ${time(s.to_ts)} 止` : ' · 当前'}</span></li>`);
  const segs = segRows.slice(0, 3).join('') + (segRows.length > 3 ? `</ul><details class="evo-more"><summary>更早的席位变动（还有 ${segRows.length - 3} 条）</summary><ul class="evo-list">${segRows.slice(3).join('')}` : '');
  const chal = (d.challengers || []).map(x => `<li><span>${esc(x.id)} · ${esc(speciesName(d, x.species))} · 适应度 ${fmt(x.fitness, 2)}</span><span>连续合格 <b>${x.streak}</b> / ${r ? r.streak : 3}</span></li>`).join('');
  return (members ? `<ul class="evo-team">${members}</ul>` :
      c ? `<h4>当前冠军 · ${esc(c.id)}</h4><p class="evo-summary">${esc(c.summary)}</p>` : '<p class="empty">当前没有通过上场门槛的策略，等待下一位守擂满 5 代的冠军。</p>') +
    (rules ? `<details class="evo-more evo-rules-fold"><summary>组合规则（点开看全文）</summary>${rules}</details>` : '') +
    (segs ? `<h4>席位变动</h4><ul class="evo-list">${segs}</ul>` : '') +
    (chal ? `<details class="evo-more"><summary>挑战者（${(d.challengers || []).length}）</summary><ul class="evo-list">${chal}</ul></details>` : '');
}

export function homeCardMarkup(d) {
  if (!d) return '<span class="module-label">04 / 自主进化引擎 <span class="module-arrow">↗</span></span><span class="evo-orbit" aria-hidden="true"><i></i><i></i><i></i><b>✦</b></span><span class="evo-home-gen">策略进化</span><span class="evo-home-main">实盘信号来自自主进化的冠军组合</span><span class="muted">查看基因池与冠军组合 →</span>';
  const lead = d.paper?.leader?.id && (d.team || []).find(t => t.id === d.paper.leader.id);
  const c = lead || d.champion, last = d.history.at(-1);
  const n = teamIds(d).length;
  return `<span class="module-label">04 / 自主进化引擎 <span class="module-arrow">↗</span></span><span class="evo-orbit" aria-hidden="true"><i></i><i></i><i></i><b>✦</b></span><span class="evo-home-gen">第 ${d.generation} 代</span><span class="evo-home-main">${c ? `冠军组合 ${n} 个 · ${lead ? '第一名' : '领头'} ${esc(c.id)} ${esc(speciesName(d, c.species))} · 样本外 <b class="${tone(c.test.ret)}">${signed(c.test.ret, 1)}%</b>` : '等待第一个样本外合格的策略'}</span>` +
    `<span class="muted">本代合格 ${last ? last.qualified : '—'} / ${d.stats.population} · 查看基因池与冠军组合 →</span>`;
}

export function dataCaption(d) {
  const x = d.data, g = d.gate;
  return `数据：${x.instruments.length > 8 ? `成交额前 ${x.instruments.length} 的 USDT 永续（${x.instruments.slice(0, 5).map(coin).join(' / ')} 等）` : x.instruments.map(coin).join(' / ')} · 1 小时 K 线 · 共 ${fmt(x.bars, 0)} 根。训练集 ${date(x.train_from)} – ${date(x.train_to)}（${Math.round((x.train_share ?? .7) * 100)}%），样本外 ${date(x.test_from)} – ${date(x.test_to)}${x.final_from ? `，终审 ${date(x.final_from)} – ${date(x.final_to)}（最新的一段，不参与打分和繁殖，只决定谁能上场）` : '（策略进化时从没见过）'}。` +
    `样本外合格条件：收益 > ${g.min_ret}%、最大回撤 < ${g.max_dd}%、交易 ≥ ${g.min_trades} 次${d.final_gate ? `；终审：收益 > ${d.final_gate.min_ret}%、最大回撤 < ${d.final_gate.max_dd}%、交易 ≥ ${d.final_gate.min_trades} 次` : ''}。回测与纸面交易共用同一套执行逻辑（下一根开盘成交、手续费 0.05%、滑点 0.02%、同根 K 线同时触及止损与止盈按止损计）。更新 ${time(d.updated_at)} UTC+7。${updateSchedule(d.updated_at).line}`;
}
