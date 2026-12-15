// 策略进化 page · 实盘 AI 复盘 (2026-12-15): the latest daily AI review of the live strategy-evolution log and the
// pending proposals, from live.json snapshot.ai_status.grok.evolution (tools/strategy_review_ai.py writes the log).
// Proposals are only shown; nothing on the dashboard applies them. Pure function (unit-tested).
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const when7 = iso => { const t = Date.parse(iso); return Number.isFinite(t) ? new Date(t + 7 * 3600000).toISOString().slice(0, 16).replace('T', ' ') : '—'; };

export function evolutionOf(snapshot) {
  const e = snapshot?.ai_status?.grok?.evolution;
  return e && typeof e === 'object' ? e : null;
}

export function aiReviewMarkup(snapshot) {
  const e = evolutionOf(snapshot);
  if (!e || !(e.last_reviewed_at || e.last_reviewed_summary)) return '<p class="empty">暂无 AI 复盘记录</p>';
  const findings = Array.isArray(e.last_reviewed_findings) ? e.last_reviewed_findings.filter(x => typeof x === 'string' && x) : [];
  const props = Array.isArray(e.proposals) ? e.proposals.filter(p => p && typeof p.change === 'string') : [];
  const pending = Number.isFinite(Number(e.pending_proposals)) ? Number(e.pending_proposals) : props.length;
  const meta = [`复盘时间 ${when7(e.last_reviewed_at)}（UTC+7）`, e.last_reviewed_day ? `复盘日期 ${esc(e.last_reviewed_day)}` : null,
    e.last_reviewed_by ? `审查 ${esc(e.last_reviewed_by)}` : null].filter(Boolean).join(' · ');
  const list = props.length ? `<ol class="evo-ai-props">${props.map(p => `<li><b>#${esc(p.id ?? '')} ${esc(p.change)}</b>${p.rationale ? `<p>${esc(p.rationale)}</p>` : ''}<small class="muted">待定 · 需你确认后才会修改${p.created_at ? ` · ${when7(p.created_at)}` : ''}</small></li>`).join('')}</ol>`
    : `<p class="muted">${pending > 0 ? `待定提案 ${pending} 条` : '暂无待定提案'}</p>`;
  return `<div class="evo-ai-review"><p class="muted" style="font-size:11px">${meta}</p><p class="evo-ai-summary">${esc(e.last_reviewed_summary || '—')}</p>`
    + (findings.length ? `<ul class="evo-ai-findings">${findings.map(f => `<li>${esc(f)}</li>`).join('')}</ul>` : '')
    + `<h3 style="font-size:13px;margin:14px 0 6px">待定提案 <span class="pill">${pending}</span></h3>${list}`
    + '<p class="muted" style="font-size:10px;margin-top:10px">提案只记录，永远不会自动生效；改不改参数由你决定。</p></div>';
}
