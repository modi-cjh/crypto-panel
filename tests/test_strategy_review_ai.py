"""tools/strategy_review_ai.py: daily AI strategy-evolution review. No network: the model call is a fake."""
import datetime as dt
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import strategy_evolution as sev  # noqa: E402
import strategy_review_ai as rv  # noqa: E402
import ai_status as ai  # noqa: E402

NOW = dt.datetime(2026, 12, 15, 17, 10, tzinfo=dt.timezone.utc)   # 00:10 UTC+7 on 12-16


def doc():
    d = sev.new_doc(NOW)
    for day, pnl in (('2026-12-14', -5.0), ('2026-12-15', 12.0)):
        r = sev.day_entry(d, day, 700.0, NOW)
        r.update(end_equity=700 + pnl, pnl_usdt=pnl, pnl_pct=round(pnl / 7, 4), trades_closed=2, wins=1, losses=1, win_rate=0.5, runs=20)
    d['current_params'] = dict(daily_stop=.25, risk_cap=.02, max_open=6, max_side=4, max_new=3, leverage_max=20, paused=True)
    d['changes'] = [dict(date='2026-12-15', by='user', summary='日亏硬停改回 25%', param='daily_stop', old='0.20', new='0.25')]
    return d


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        self.live = self.data / 'okx_live'
        self.live.mkdir()
        self.file = self.live / 'strategy_evolution.json'
        self.file.write_text(json.dumps(doc(), ensure_ascii=False))
        (self.live / 'state.json').write_text(json.dumps(dict(paused=True, halted=False)))

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args, stdin=None):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), patch.object(sys, 'stdin', io.StringIO(stdin or '')):
            code = rv.main(['--data', str(self.data), *args])
        return code, out.getvalue(), err.getvalue()


class ContextAndRecord(Base):
    def test_previous_day_and_context(self):
        self.assertEqual(rv.previous_day(NOW), '2026-12-15')
        code, out, _ = self.cli('context', '--date', '2026-12-15')
        c = json.loads(out)
        self.assertEqual(code, 0)
        self.assertTrue(c['day_found'])
        self.assertEqual(c['day_record']['pnl_usdt'], 12.0)
        self.assertEqual([d['date'] for d in c['recent_days']], ['2026-12-14'])
        self.assertEqual(c['tunable_params']['risk_cap']['clamp'], [.005, .05])
        self.assertNotIn('daily_stop', c['tunable_params'])

    def test_record_writes_review_pending_proposals_and_heartbeat(self):
        review = dict(summary='12-15 盈利 12 U，胜率 50%。', findings=['平仓 2 笔'], mood='bullish', day='2026-12-15', model='manual',
                      proposals=[dict(param='risk_cap', current=.02, proposed=.015, rationale='回撤偏大', expected_effect='降低单笔风险'),
                                 dict(param='max_new', proposed=30, rationale='超出范围'),
                                 dict(param='daily_stop', proposed=.2, rationale='不可调'),
                                 dict(param='max_open', proposed=6, rationale='与当前相同')])
        code, out, err = self.cli('record', '--input', '-', stdin=json.dumps(review, ensure_ascii=False))
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        self.assertFalse(res['applied'])
        self.assertEqual(len(res['proposal_ids']), 1)
        self.assertEqual(len(res['dropped']), 2)
        d = json.loads(self.file.read_text())
        self.assertEqual(d['last_reviewed']['by'], 'grok (manual)')
        self.assertEqual(d['last_reviewed']['day'], '2026-12-15')
        self.assertIn('发现：平仓 2 笔', d['last_reviewed']['summary'])
        p = d['proposals'][0]
        self.assertEqual((p['status'], p['param'], p['current'], p['proposed']), ('pending', 'risk_cap', .02, .015))
        self.assertEqual(d['current_params']['risk_cap'], .02)            # never applied
        self.assertEqual(json.loads((self.live / 'state.json').read_text()), dict(paused=True, halted=False))
        g = json.loads((self.live / 'grok_status.json').read_text())
        self.assertEqual((g['kind'], g['mood']), ('evolution', 'bullish'))
        self.assertIn('策略进化 AI 复盘 2026-12-15', g['summary'])
        # recording the same proposal again does not duplicate it
        self.cli('record', '--input', '-', stdin=json.dumps(review, ensure_ascii=False))
        self.assertEqual(len(json.loads(self.file.read_text())['proposals']), 1)

    def test_record_rejects_missing_summary(self):
        with self.assertRaises(ValueError):
            rv.validate_review(dict(findings=['x']))


class Run(Base):
    def fake(self, answers):
        calls = []
        def caller(messages, key, model, base):
            calls.append(model)
            a = answers[model]
            if isinstance(a, Exception):
                raise a
            return json.dumps(a, ensure_ascii=False), dict(prompt_tokens=900, completion_tokens=400, cost=0.012), model
        return caller, calls

    def run_cli(self, caller, *args):
        with patch.object(rv, 'call_model', caller), patch.dict('os.environ', {'DEEPSEEK_API_KEY': 'test-key', 'DEEPSEEK_MODEL': 'deepseek/deepseek-v4-flash'}):
            return self.cli('run', *args)

    def test_run_uses_grok_and_records(self):
        caller, calls = self.fake({'x-ai/grok-4.7': dict(summary='昨日盈利。', findings=['胜率 50%'], proposals=[])})
        code, out, err = self.run_cli(caller, '--date', '2026-12-15')
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        self.assertEqual((calls, res['model'], res['cost_usd']), (['x-ai/grok-4.7'], 'x-ai/grok-4.7', 0.012))
        d = json.loads(self.file.read_text())
        self.assertEqual(d['last_reviewed']['by'], 'grok (x-ai/grok-4.7)')
        self.assertEqual(d['proposals'], [])
        # second run for the same day is skipped (one call per day)
        code, out, _ = self.run_cli(caller, '--date', '2026-12-15')
        self.assertIn('skipped', out)
        self.assertEqual(len(calls), 1)

    def test_falls_back_to_deepseek(self):
        caller, calls = self.fake({'x-ai/grok-4.7': rv.ModelError('x-ai/grok-4.7: HTTP 404'),
                                   'deepseek/deepseek-v4-flash': dict(summary='备用模型复盘。', proposals=[])})
        code, out, err = self.run_cli(caller, '--date', '2026-12-15')
        self.assertEqual(code, 0, err)
        self.assertEqual(calls, ['x-ai/grok-4.7', 'deepseek/deepseek-v4-flash'])
        self.assertEqual(json.loads(self.file.read_text())['last_reviewed']['model'], 'deepseek/deepseek-v4-flash')

    def test_dry_run_writes_nothing(self):
        before = self.file.read_text()
        caller, _ = self.fake({'x-ai/grok-4.7': dict(summary='试跑。', proposals=[])})
        code, out, err = self.run_cli(caller, '--date', '2026-12-15', '--dry-run')
        self.assertEqual(code, 0, err)
        self.assertEqual(self.file.read_text(), before)
        self.assertFalse((self.live / 'grok_status.json').exists())

    def test_missing_day_records_short_review_without_call(self):
        caller, calls = self.fake({})
        code, out, err = self.run_cli(caller, '--date', '2026-12-10')
        self.assertEqual(code, 0, err)
        self.assertEqual(calls, [])
        self.assertIn('没有这一天的记录', json.loads(self.file.read_text())['last_reviewed']['summary'])

    def test_public_view_includes_review_and_pending_proposals(self):
        review = rv.validate_review(dict(summary='复盘', findings=['发现'], proposals=[dict(param='max_new', proposed=2, rationale='少开')]))
        rv.record_review(self.file, review, '2026-12-15')
        (self.live / 'grok_status.json').write_text(json.dumps(dict(web_ok=True)))
        e = ai.fresh_view(self.live)['grok']['evolution']
        self.assertEqual(e['last_reviewed_findings'], ['发现'])
        self.assertEqual(e['proposals'][0]['param'], 'max_new')
        self.assertEqual(e['pending_proposals'], 1)
        self.assertNotIn('current_params', json.dumps(e))


if __name__ == '__main__':
    unittest.main()
