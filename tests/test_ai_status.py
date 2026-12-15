"""tools/ai_status.py + tools/grok_status.py: AI 节点状态. No network: the OpenRouter /key check is a fake `http`;
the trader / live_readapi integration uses the same fakes as their own tests."""
import datetime as dt
import io
import json
import os
import socket
import stat
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ai_status as ai  # noqa: E402
import grok_status as gs  # noqa: E402
import live_sync as ls  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent)); from ug111_legacy import setUpModule, tearDownModule  # noqa: E402,F401 UG-111: trend filter off for these older suites

NOW = dt.datetime(2026, 12, 14, 10, 0, tzinfo=dt.timezone.utc)
DS_KEY = 'sk-or-v1-' + 'ab12' * 16        # shaped like an OpenRouter key; fake


def fake_http(code=200, body=None, exc=None, calls=None):
    def http(url, headers, timeout):
        if calls is not None:
            calls.append((url, dict(headers), timeout))
        if exc:
            raise exc
        return code, json.dumps(body if body is not None else {'data': {
            'label': 'sk-or-v1-ab1...ab12', 'limit': 20, 'limit_remaining': 17.25, 'usage': 2.75, 'is_free_tier': False}}).encode()
    return http


def ticking(step=0.25):
    t = [100.0]

    def clock():
        t[0] += step
        return t[0]
    return clock


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        self.live = self.data / 'okx_live'
        (self.live / 'ai_supervisor').mkdir(parents=True)
        self.env = {'DEEPSEEK_API_KEY': DS_KEY}

    def tearDown(self):
        self.tmp.cleanup()

    def journal(self, *rows, junk=False):
        with open(self.live / 'ai_supervisor' / 'journal.jsonl', 'a', encoding='utf-8') as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + '\n')
            if junk:
                f.write('{"ts": "2026-12-14T09:59:00Z", "kind": "ga')     # half-written last line

    def grok(self, **over):
        doc = dict(last_delivery_at='2026-12-14T08:00:00Z', summary='最新新闻情绪：中性', web_ok=True, checked_at='2026-12-14T08:00:00Z')
        doc.update(over)
        (self.live / 'grok_status.json').write_text(json.dumps(doc, ensure_ascii=False))


class KeyCheck(Base):
    def test_ok_records_limits_and_latency_never_the_key_or_label(self):
        calls = []
        out = ai.key_check(self.env, fake_http(calls=calls), ticking(.42))
        self.assertEqual((out['ok'], out['http'], out['latency_s']), (True, 200, .42))
        self.assertEqual((out['limit'], out['limit_remaining'], out['usage']), (20.0, 17.25, 2.75))
        self.assertNotIn('label', out)
        (url, headers, timeout), = calls
        self.assertEqual(url, 'https://openrouter.ai/api/v1/key')
        self.assertEqual(headers['Authorization'], 'Bearer ' + DS_KEY)
        self.assertLessEqual(timeout, 15)
        self.assertNotIn(DS_KEY, json.dumps(out))

    def test_base_url_from_env(self):
        calls = []
        ai.key_check(dict(self.env, DEEPSEEK_BASE_URL='https://openrouter.ai/api/v1/'), fake_http(calls=calls))
        self.assertEqual(calls[0][0], 'https://openrouter.ai/api/v1/key')

    def test_401_is_red_with_code(self):
        out = ai.key_check(self.env, fake_http(code=401, body={}))
        self.assertFalse(out['ok'])
        self.assertEqual(out['http'], 401)
        self.assertIn('401', out['error'])

    def test_timeout_and_network_errors_never_raise(self):
        for exc in (socket.timeout('timed out'), TimeoutError(), urllib.error.URLError('dns'), OSError('x')):
            out = ai.key_check(self.env, fake_http(exc=exc))
            self.assertFalse(out['ok'])
            self.assertIsNone(out['http'])
            self.assertIn('连不上', out['error'])

    def test_no_key_makes_no_request(self):
        calls = []
        out = ai.key_check({}, fake_http(calls=calls))
        self.assertFalse(out['ok'])
        self.assertEqual(calls, [])
        self.assertEqual(out['error'], ai.NO_KEY)

    def test_bad_json_body_still_ok(self):
        def http(url, headers, timeout):
            return 200, b'not json'
        out = ai.key_check(self.env, http)
        self.assertTrue(out['ok'])
        self.assertIsNone(out.get('limit'))


class Journal(Base):
    def test_no_journal(self):
        j = ai.journal_view(self.live / 'ai_supervisor')
        self.assertEqual(j['line'], '暂无调用')
        self.assertIsNone(j['last_call_at'])

    def test_gate_rows(self):
        self.journal(
            dict(ts='2026-12-14T07:00:00Z', kind='check', mode='shadow', usage={}, decision=dict(action='none', summary_zh='平稳'), error=None),
            dict(ts='2026-12-14T08:00:00Z', kind='gate', inst='BTC-USDT-SWAP', key='k1', side=-1, usage={}, raw='{}',
                 approved=True, confidence=75, reason='波动 2%'),
            dict(ts='2026-12-14T09:00:00Z', kind='gate', inst='ETH-USDT-SWAP', key='k2', side=1, usage={}, raw='{}',
                 approved=False, confidence=60, reason='新闻风险高'), junk=True)
        j = ai.journal_view(self.live / 'ai_supervisor')
        self.assertEqual(j['line'], '最近审批：拒绝 ETH 多 · 信心 60')
        self.assertEqual((j['last_call_at'], j['last_ok_at'], j['last_error'], j['calls']), ('2026-12-14T09:00:00Z', '2026-12-14T09:00:00Z', None, 3))
        self.assertIsNone(j['call_latency_s'])

    def test_approve_line(self):
        self.journal(dict(ts='2026-12-14T08:00:00Z', kind='gate', inst='BTC-USDT-SWAP', side=-1, approved=True, confidence=75))
        self.assertEqual(ai.journal_view(self.live / 'ai_supervisor')['line'], '最近审批：批准 BTC 空 · 信心 75')

    def test_error_row_and_latency(self):
        self.journal(dict(ts='2026-12-14T08:00:00Z', kind='gate', inst='BTC-USDT-SWAP', side=1, approved=True, confidence=70, latency_s=3.21),
                     dict(ts='2026-12-14T09:00:00Z', kind='gate', inst='SOL-USDT-SWAP', key='k', error='DeepSeek HTTP 429', latency=1.5))
        j = ai.journal_view(self.live / 'ai_supervisor')
        self.assertEqual(j['last_error'], 'DeepSeek HTTP 429')
        self.assertEqual(j['last_ok_at'], '2026-12-14T08:00:00Z')
        self.assertEqual(j['call_latency_s'], 1.5)
        self.assertEqual(j['line'], '最近审批出错：SOL · DeepSeek HTTP 429')

    def test_anomaly_skip_and_no_key_rows_are_not_model_calls(self):
        self.journal(dict(ts='2026-12-14T08:00:00Z', kind='gate', inst='BTC-USDT-SWAP', side=1, approved=True, confidence=70),
                     dict(ts='2026-12-14T08:30:00Z', kind='check', error=ai.NO_KEY, decision=dict(action='none')),
                     dict(ts='2026-12-14T09:00:00Z', kind='gate', inst='DOGE-USDT-SWAP', side=-1, approved=False, model_called=False,
                          reason='盘中异动严重'),
                     dict(ts='2026-12-14T09:10:00Z', kind='clear', hold_off_until='2026-12-14T15:10:00Z'))
        j = ai.journal_view(self.live / 'ai_supervisor')
        self.assertEqual(j['last_call_at'], '2026-12-14T08:00:00Z')
        self.assertIsNone(j['last_error'])
        self.assertEqual(j['line'], '最近审批：拒绝 DOGE 空 · 盘中异动，未调用模型')

    def test_check_and_review_lines(self):
        self.journal(dict(ts='2026-12-14T08:00:00Z', kind='check', decision=dict(action='pause_entries', summary_zh='BTC 1 小时跌 5%')))
        self.assertEqual(ai.journal_view(self.live / 'ai_supervisor')['line'], '最近监督：暂停开新仓 · BTC 1 小时跌 5%')
        self.journal(dict(ts='2026-12-14T09:00:00Z', kind='review', error='DeepSeek 输出被截断'))
        self.assertEqual(ai.journal_view(self.live / 'ai_supervisor')['line'], '最近复盘出错：DeepSeek 输出被截断')

    def test_reads_only_the_tail(self):
        rows = [dict(ts='2026-12-14T08:00:00Z', kind='gate', inst='BTC-USDT-SWAP', side=1, error='old error')]
        rows += [dict(ts='2026-12-14T09:00:00Z', kind='clear')] * (ai.JOURNAL_TAIL + 5)
        self.journal(*rows)
        j = ai.journal_view(self.live / 'ai_supervisor')
        self.assertEqual(j['calls'], 0)
        self.assertEqual(j['line'], '暂无调用')


class Refresh(Base):
    def test_green_when_key_valid_and_no_calls(self):
        self.grok()
        doc = ai.refresh(self.data, self.env, NOW, fake_http())
        self.assertTrue(doc['deepseek']['ok'])
        self.assertEqual(doc['deepseek']['line'], '暂无调用')
        self.assertTrue(doc['grok']['ok'])
        saved = json.loads((self.live / 'ai_status.json').read_text())
        self.assertEqual(saved['checked_at'], '2026-12-14T10:00:00Z')
        self.assertEqual(stat.S_IMODE((self.live / 'ai_status.json').stat().st_mode), 0o600)
        self.assertNotIn(DS_KEY, (self.live / 'ai_status.json').read_text())
        self.assertNotIn('sk-or-v1', (self.live / 'ai_status.json').read_text())

    def test_red_when_latest_call_errored(self):
        self.journal(dict(ts='2026-12-14T09:00:00Z', kind='gate', inst='BTC-USDT-SWAP', key='k', error='DeepSeek 请求失败：URLError'))
        doc = ai.refresh(self.data, self.env, NOW, fake_http())
        self.assertFalse(doc['deepseek']['ok'])
        self.assertIn('URLError', doc['deepseek']['reason'])

    def test_red_when_key_invalid_or_unreachable(self):
        self.assertFalse(ai.refresh(self.data, self.env, NOW, fake_http(code=401))['deepseek']['ok'])
        doc = ai.refresh(self.data, self.env, NOW, fake_http(exc=socket.timeout()))
        self.assertFalse(doc['deepseek']['ok'])
        self.assertIn('连不上', doc['deepseek']['reason'])

    def test_never_raises(self):
        with mock.patch.object(ai, 'deepseek_status', side_effect=RuntimeError('boom')), \
                mock.patch.object(ai, 'write_private', side_effect=PermissionError()):
            doc = ai.refresh(self.data, self.env, NOW, fake_http())
        self.assertFalse(doc['deepseek']['ok'])
        self.assertEqual(doc['write_error'], 'PermissionError')

    def test_grok_colours(self):
        view = lambda **over: ai.grok_view(dict(dict(last_delivery_at='2026-12-14T08:00:00Z', web_ok=True, summary='x'), **over), NOW)
        self.assertTrue(view()['ok'])
        self.assertFalse(view(web_ok=False)['ok'])
        self.assertFalse(view(last_delivery_at='2026-12-13T09:00:00Z')['ok'])          # 25 h
        self.assertIn('24', view(last_delivery_at='2026-12-13T09:00:00Z')['reason'])
        self.assertFalse(view(web_ok='yes')['ok'])
        self.assertFalse(ai.grok_view(None, NOW)['ok'])


class Whitelist(Base):
    def test_public_view_fixed_fields_and_secret_check(self):
        self.grok(summary='情绪偏多\x1b[31m ' + DS_KEY + ' ' + 'x' * 300, extra='nope')
        self.journal(dict(ts='2026-12-14T09:00:00Z', kind='gate', inst='BTC-USDT-SWAP', side=1, approved=True, confidence=80,
                          raw='{"secret": "' + DS_KEY + '"}'))
        with mock.patch.dict(os.environ, {'DEEPSEEK_API_KEY': DS_KEY}):
            view = ai.public_view(ai.refresh(self.data, self.env, NOW, fake_http()))
            text = json.dumps(view, ensure_ascii=False)
            self.assertNotIn(DS_KEY, text)
        self.assertEqual(set(view), {'checked_at', 'deepseek', 'grok'})
        self.assertLessEqual(set(view['deepseek']), {'ok', 'reason', 'key_ok', 'key_http', 'key_latency_s', 'call_latency_s', 'limit',
                                                     'limit_remaining', 'usage', 'calls', 'last_call_at', 'last_ok_at', 'last_error',
                                                     'last_error_at', 'line'})
        self.assertEqual(set(view['grok']), {'ok', 'summary', 'web_ok', 'last_delivery_at', 'checked_at'})
        self.assertLessEqual(len(view['grok']['summary']), ai.TEXT_MAX)
        self.assertNotIn('\x1b', view['grok']['summary'])
        self.assertFalse(ls.secret_problems(text))
        ls.checked({'ai_status': view}, 'x')                                            # no SyncError

    def test_numbers_sanitized(self):
        doc = dict(checked_at='2026-12-14T10:00:00Z', deepseek=dict(ok='yes', key_http=99999, key_latency_s=float('nan'), limit='1e400',
                                                                    usage=-3, calls=-1, last_call_at='yesterday', line=['x']))
        v = ai.public_view(doc)['deepseek']
        self.assertEqual(v, dict(ok=True, usage=-3.0))
        self.assertIsNone(ai.public_view({}))
        self.assertIsNone(ai.public_view('x'))

    def test_fresh_grok_overrides_and_recolours(self):
        doc = dict(checked_at='2026-12-14T09:55:00Z', deepseek=dict(ok=True, line='暂无调用'),
                   grok=dict(ok=False, reason='暂无心跳'))
        grok = dict(last_delivery_at='2026-12-14T09:58:00Z', summary='最新新闻情绪：偏空', web_ok=True, checked_at='2026-12-14T09:58:00Z')
        v = ai.public_view(doc, grok=grok, now=NOW)
        self.assertTrue(v['grok']['ok'])
        self.assertEqual(v['grok']['summary'], '最新新闻情绪：偏空')
        old = ai.public_view(doc, grok=grok, now=NOW + dt.timedelta(hours=25))
        self.assertFalse(old['grok']['ok'])

    def test_fresh_view_falls_back(self):
        fallback = dict(checked_at='2026-12-14T09:55:00Z', deepseek=dict(ok=True, line='暂无调用'))
        self.assertEqual(ai.fresh_view(self.live, fallback, NOW)['deepseek']['line'], '暂无调用')
        self.assertIsNone(ai.fresh_view(self.live, None, NOW))
        self.grok()
        v = ai.fresh_view(self.live, fallback, NOW)
        self.assertTrue(v['deepseek']['ok'] and v['grok']['ok'])
        (self.live / 'ai_status.json').write_text('{broken')
        self.assertTrue(ai.fresh_view(self.live, fallback, NOW)['grok']['ok'])


class GrokDeliveries(Base):
    """Delivery log: --kind / --delivered-at / --mood, bounded history, evolution review, public whitelist."""

    def set(self, summary, at, kind=None, mood=None, now=NOW):
        return gs.set_status(self.data, summary, True, now=now, kind=kind, mood=mood,
                             delivered_at=ai.parse_ts(at) if at else None)

    def test_history_newest_first_dedup_and_bounded(self):
        self.set('最新新闻情绪：偏空（ETH 24h -6.7%）', '2026-12-14T09:32:00+07:00', 'news', 'bearish')
        self.set('日亏硬停 20% → 25%', '2026-12-14T09:41:00Z', 'evolution', 'info')
        self.set('日亏硬停 20% → 25%', '2026-12-14T09:41:00Z', 'evolution', 'info')       # same delivery again: once
        doc = json.loads((self.live / 'grok_status.json').read_text())
        self.assertEqual([r['kind'] for r in doc['history']], ['evolution', 'news'])
        self.assertEqual(doc['history'][1]['delivered_at'], '2026-12-14T02:32:00Z')        # +07:00 stored as UTC
        self.assertEqual((doc['kind'], doc['last_delivery_at']), ('evolution', '2026-12-14T09:41:00Z'))
        for i in range(30):
            self.set(f'复核 {i}', f'2026-12-14T08:{i:02d}:00Z', 'signal_review')
        doc = json.loads((self.live / 'grok_status.json').read_text())
        self.assertEqual(len(doc['history']), ai.GROK_HISTORY_MAX)
        self.assertEqual(doc['history'][0]['kind'], 'evolution')                           # an older backfill does not jump ahead

    def test_future_and_bad_kind_rejected(self):
        with self.assertRaises(SystemExit):
            self.set('x', '2026-12-14T11:00:00Z')
        with self.assertRaises(SystemExit):
            self.set('x', None, kind='gossip')
        with self.assertRaises(SystemExit), redirect_stdout(io.StringIO()), mock.patch('sys.stderr', io.StringIO()):
            gs.main(['--data', str(self.data), 'set', '--summary', 'x', '--web-ok', '1', '--delivered-at', 'yesterday'])

    def test_old_file_without_history_still_works(self):
        self.grok()
        v = ai.grok_view(json.loads((self.live / 'grok_status.json').read_text()), NOW)
        self.assertTrue(v['ok'])
        self.assertEqual(v['summary'], '最新新闻情绪：中性')
        self.assertNotIn('history', v)

    def test_public_view_whitelists_history_and_evolution(self):
        self.set('最新新闻情绪：偏空 ' + DS_KEY, '2026-12-14T09:32:00Z', 'news', 'bearish')
        self.set('开仓延迟实测：中位 3.7 秒', '2026-12-14T09:41:00Z', 'latency', 'info')
        raw = json.loads((self.live / 'grok_status.json').read_text())
        raw['history'].append(dict(id='zz', kind='news', delivered_at='2026-12-14T01:00:00Z', summary='bad id'))
        raw['history'].append(dict(id='abcdef123456', kind='hack', delivered_at='2026-12-14T01:00:00Z', summary='ok', mood='evil', x=1))
        (self.live / 'grok_status.json').write_text(json.dumps(raw, ensure_ascii=False))
        (self.live / 'strategy_evolution.json').write_text(json.dumps(dict(
            last_reviewed=dict(at='2026-12-14T09:33:38Z', by='grok', summary='初始化：日亏 20% 硬停'),
            proposals=[dict(id=1, status='pending'), dict(id=2, status='rejected')], current_params={'secret': 'x'})))
        v = ai.fresh_view(self.live, now=NOW)['grok']
        self.assertTrue(v['ok'])
        self.assertEqual((v['kind'], v['mood']), ('latency', 'info'))
        self.assertEqual(len(v['history']), 3)
        self.assertEqual(v['history'][-1], dict(id='abcdef123456', kind='other', delivered_at='2026-12-14T01:00:00Z', summary='ok'))
        self.assertEqual(v['evolution'], dict(last_reviewed_at='2026-12-14T09:33:38Z', last_reviewed_by='grok',
                                              last_reviewed_summary='初始化：日亏 20% 硬停', pending_proposals=1))
        text = json.dumps(v, ensure_ascii=False)
        self.assertNotIn(DS_KEY, text)
        self.assertEqual(ls.secret_problems(text), [])
        doc = ai.refresh(self.data, self.env, NOW, fake_http(), ticking())
        self.assertEqual(ai.public_view(doc)['grok']['evolution']['pending_proposals'], 1)


    def test_points_web_kind_and_server_pins(self):
        doc = gs.set_status(self.data, '今日新闻：偏空', True, now=NOW, kind='news', mood='bearish',
                            delivered_at=ai.parse_ts('2026-12-14T09:32:00Z'), points=['ETH 24h -6.7%', '多单爆仓为主', ' ', 'x' * 200, 'a', 'b', 'c'])
        row = doc['history'][0]
        self.assertEqual(row['points'][:2], ['ETH 24h -6.7%', '多单爆仓为主'])
        self.assertLessEqual(len(row['points']), ai.POINTS_MAX)
        self.assertTrue(all(len(x) <= ai.POINT_MAX for x in row['points']))
        gs.set_status(self.data, '联网分析：BTC 资金费率转负', True, now=NOW, kind='web', delivered_at=ai.parse_ts('2026-12-14T09:40:00Z'))
        pins = gs.pin(self.data, ref=row['id'], now=NOW)
        pins = gs.pin(self.data, note='盯 ETH 1376 支撑', now=NOW + dt.timedelta(minutes=1))
        self.assertEqual([('ref' in p, 'note' in p) for p in pins], [(False, True), (True, False)])
        with self.assertRaises(SystemExit):
            gs.pin(self.data, ref='abcdefabcdef', now=NOW)
        with self.assertRaises(SystemExit):
            gs.pin(self.data, now=NOW)
        v = ai.fresh_view(self.live, now=NOW)['grok']
        self.assertEqual(v['kind'], 'web')
        self.assertEqual(len(v['pins']), 2)
        self.assertEqual(v['history'][1]['points'][0], 'ETH 24h -6.7%')
        left = gs.pin(self.data, unpin=row['id'])
        self.assertEqual(len(left), 1)
        raw = json.loads((self.live / 'grok_status.json').read_text())
        raw['pins'].append(dict(id='nothex!', at='2026-12-14T09:00:00Z', note='x'))
        (self.live / 'grok_status.json').write_text(json.dumps(raw, ensure_ascii=False))
        self.assertEqual(len(ai.fresh_view(self.live, now=NOW)['grok']['pins']), 1)
        with redirect_stdout(io.StringIO()):
            code = gs.main(["--data", str(self.data), "unpin", "--id", left[0]["id"]])
        self.assertEqual(code, 0)


class GrokCli(Base):
    def run_cli(self, *argv):
        out = io.StringIO()
        with redirect_stdout(out):
            code = gs.main(['--data', str(self.data), *argv])
        return code, out.getvalue()

    def test_set_and_show(self):
        code, out = self.run_cli('set', '--summary', '最新新闻情绪：中性\x07\n第二行' + '长' * 200, '--web-ok', '1')
        self.assertEqual(code, 0)
        path = self.live / 'grok_status.json'
        doc = json.loads(path.read_text())
        self.assertEqual(set(doc), {'last_delivery_at', 'summary', 'web_ok', 'checked_at', 'kind', 'mood', 'history'})
        self.assertEqual((doc['kind'], doc['mood'], len(doc['history'])), ('other', None, 1))
        self.assertTrue(doc['web_ok'])
        self.assertTrue(ls.STAMP_RE.match(doc['last_delivery_at']))
        self.assertNotIn('\x07', doc['summary']); self.assertNotIn('\n', doc['summary'])
        self.assertLessEqual(len(doc['summary']), 120)
        self.assertTrue(doc['summary'].startswith('最新新闻情绪：中性 第二行'))
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual([p.name for p in self.live.iterdir() if p.name.startswith('.')], [])     # no tmp left behind
        code, out = self.run_cli('show')
        self.assertTrue(json.loads(out)['view']['ok'])

    def test_web_ok_0_and_check_only_keeps_delivery(self):
        self.run_cli('set', '--summary', 'a', '--web-ok', '1')
        first = json.loads((self.live / 'grok_status.json').read_text())['last_delivery_at']
        gs.set_status(self.data, 'b', False, delivered=False, now=NOW + dt.timedelta(days=30))
        doc = json.loads((self.live / 'grok_status.json').read_text())
        self.assertEqual(doc['last_delivery_at'], first)
        self.assertFalse(doc['web_ok'])
        self.assertEqual(doc['checked_at'], '2027-01-13T10:00:00Z')

    def test_bad_flag_and_missing_dir(self):
        with self.assertRaises(SystemExit), redirect_stdout(io.StringIO()), mock.patch('sys.stderr', io.StringIO()):
            gs.main(['--data', str(self.data), 'set', '--summary', 'x', '--web-ok', 'maybe'])
        with self.assertRaises(SystemExit):
            gs.set_status(self.data / 'nope', 'x', True)

    def test_root_chowns_to_directory_owner(self):
        st = self.live.stat()
        with mock.patch.object(ai.os, 'geteuid', return_value=0), mock.patch.object(ai.os, 'fchown') as chown:
            gs.set_status(self.data, 'x', True, now=NOW)
        self.assertEqual(chown.call_args[0][1:], (st.st_uid, st.st_gid))

    def test_ai_status_cli(self):
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('DEEPSEEK_API_KEY', None)
            self.assertEqual(ai.main(['--data', str(self.data), 'refresh']), 0)      # no key → no network, red
        self.assertFalse(json.loads(out.getvalue())['deepseek']['ok'])
        out = io.StringIO()
        with redirect_stdout(out):
            ai.main(['--data', str(self.data), 'show'])
        self.assertIn('deepseek', json.loads(out.getvalue()))


class Integration(Base):
    def test_live_sync_snapshot_carries_whitelisted_section(self):
        from test_live_sync import sample_state, sample_summary
        view = ai.public_view(ai.refresh(self.data, self.env, NOW, fake_http()))
        summary = sample_summary(ai_status=dict(view, junk='x', deepseek=dict(view['deepseek'], raw='y')))
        snap = ls.build_snapshot(summary, sample_state())
        self.assertEqual(snap['ai_status']['deepseek']['line'], '暂无调用')
        self.assertNotIn('junk', snap['ai_status']); self.assertNotIn('raw', snap['ai_status']['deepseek'])
        ls.checked(snap, 'snapshot.json')
        self.assertNotIn('ai_status', ls.build_snapshot(sample_summary(), sample_state()))

    def test_live_readapi_reads_files_every_refresh(self):
        import live_readapi as ra
        from test_live_readapi import FakeClient, fake_public, FAKE_KEY, FAKE_SECRET
        from test_live_sync import ACTIONS, sample_state, sample_summary
        (self.live / 'summary.json').write_text(json.dumps(sample_summary(ai_status=dict(
            checked_at='2026-12-14T09:55:00Z', deepseek=dict(ok=True, line='暂无调用')))))
        (self.live / 'state.json').write_text(json.dumps(sample_state()))
        (self.live / 'actions.jsonl').write_text(ACTIONS)
        with mock.patch.dict(os.environ, {'OKX_API_KEY': FAKE_KEY, 'OKX_API_SECRET': FAKE_SECRET, 'OKX_API_PASSPHRASE': 'Pass-Phrase-77'}), \
                mock.patch.object(ai, 'http_get', side_effect=AssertionError('no network in readapi')):
            feed = ra.Feed(self.live, FakeClient(), public=fake_public, clock=lambda: 1794760000.0)
            self.assertTrue(feed.refresh_live())
            snap = json.loads(feed.get('/live.json'))['snapshot']
            self.assertEqual(snap['ai_status']['deepseek']['line'], '暂无调用')     # summary fallback
            self.assertNotIn('grok', snap['ai_status'])
            gs.set_status(self.data, '最新新闻情绪：中性', True)
            self.assertTrue(feed.refresh_live())
            snap = json.loads(feed.get('/live.json'))['snapshot']
            self.assertEqual(snap['ai_status']['grok']['summary'], '最新新闻情绪：中性')
            self.assertTrue(snap['ai_status']['grok']['ok'])

    def test_trader_stores_ai_status_and_survives_failures(self):
        from test_okx_live_mode import LiveModeBase

        class T(LiveModeBase):
            def runTest(self):
                pass
        case = T()
        case.setUp()
        try:
            live = dict(OKX_TRADING_MODE='live', OKX_DRY_RUN='0')
            fake = dict(checked_at='2026-12-14T09:55:00Z', deepseek=dict(ok=True, line='暂无调用'))
            with mock.patch.object(ai, 'refresh', return_value=fake) as refresh:
                text, code = case.main(**live)
            self.assertIsNone(code, text)
            refresh.assert_called_once()
            summary = json.loads((case.data / 'okx_live' / 'summary.json').read_text())
            self.assertEqual(summary['ai_status']['deepseek']['line'], '暂无调用')
            with mock.patch.object(ai, 'refresh', side_effect=RuntimeError('boom')):
                text, code = case.main(**live)
            self.assertIsNone(code, text)
            self.assertIn('AI 节点状态检查失败', text)
        finally:
            for c in reversed(case._cleanups):
                c[0](*c[1], **c[2])


if __name__ == '__main__':
    unittest.main()
