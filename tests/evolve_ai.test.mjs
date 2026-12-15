import test from 'node:test';
import assert from 'node:assert/strict';
import { aiReviewMarkup } from '../assets/evolve-ai.mjs';

test('AI review panel shows the latest review, findings and pending proposals, escaped', () => {
  const html = aiReviewMarkup({ ai_status: { grok: { evolution: {
    last_reviewed_at: '2026-12-15T17:10:00Z', last_reviewed_by: 'grok (x-ai/grok-4.7)', last_reviewed_day: '2026-12-15',
    last_reviewed_summary: '昨日盈利 <b>12</b> U', last_reviewed_findings: ['胜率 50%'], pending_proposals: 1,
    proposals: [{ id: 1, change: 'risk_cap 0.02 → 0.015', rationale: '回撤偏大', created_at: '2026-12-15T17:10:00Z' }] } } } });
  assert.match(html, /2026-12-16 00:10（UTC\+7）/);
  assert.match(html, /昨日盈利 &lt;b&gt;12&lt;\/b&gt; U/);
  assert.match(html, /胜率 50%/);
  assert.match(html, /risk_cap 0.02 → 0.015/);
  assert.match(html, /不会自动生效/);
  assert.match(aiReviewMarkup({}), /暂无 AI 复盘记录/);
});
