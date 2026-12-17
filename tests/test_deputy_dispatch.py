"""Exercise real console/queue delivery with only the provider transport substituted."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench import console
from workbench.blind.common import put, read, sha
from workbench.clone import deepseek, deputy, paired, queue


class ReviewFlow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root/'device.lock').touch()
        apk = self.root/'clone-probe.apk'
        apk.write_bytes(b'offline')
        apk.with_suffix('.apk.sha256').write_text(sha(apk.read_bytes()))
        self.enterContext(patch.object(paired, 'APK', apk))
        self.enterContext(patch.dict(deepseek.os.environ, ATW_DEEPSEEK_OFFLINE='0'))
        self.enterContext(patch.object(deepseek.sys, 'platform', 'linux'))
        self.config = self.enterContext(patch.object(deepseek, '_configured', return_value='test-only'))
        self.http = self.enterContext(patch.object(deepseek, 'HTTPSConnection'))
        self.conn = self.http.return_value
        self.reply = self.conn.getresponse.return_value
        self.reply.status = 200
        self.sample = dict(focus='L01', diagnosis='需要复查基线登记是否缺失',
                           counterexample='若登记尚未完成，可能被误判为设备异常',
                           check='对照基线和任务状态记录')
        self.answer(self.sample)

    def answer(self, value):
        self.reply.read.return_value = json.dumps(
            dict(model='deepseek-flash', usage=dict(total_tokens=230, misc='hidden'),
                 choices=[dict(finish_reason='stop',
                               message=dict(role='assistant', content=json.dumps(value)))]),
            ensure_ascii=False).encode()

    def run_once(self):
        with console.Console(self.root) as server:
            key = server.submit(None)
            server.worker.join(timeout=10)
            self.assertFalse(server.worker.is_alive())
            folder = self.root/'clone-v1'/key
            self.assertEqual(read(folder/'task.json')['status'], 'blocked')
            visible = server.tasks()['tasks'][0]['deputy']
            raw = read(folder/'deputy.json')
            self.assertEqual(visible['status'], raw['status'])
            if raw['status'] == 'completed':
                self.assertEqual(visible, raw)
            else:
                self.assertNotIn('result', visible)
            return folder

    def test_request_follows_release_and_is_never_repeated(self):
        def check(*args):
            with queue.exclusive(self.root/'device.lock'):
                self.assertEqual(args[:2], ('POST','/chat/completions'))
                self.assertNotIn('ui-', args[2].decode())
                self.assertNotIn('tools', json.loads(args[2]))
        self.conn.request.side_effect = check
        folder = self.run_once()
        receipt = read(folder/'deputy.json')
        self.assertEqual(receipt['status'], 'completed')
        self.assertEqual(receipt['result'], self.sample)
        self.assertEqual(receipt['usage'], {'total_tokens':230})
        self.assertEqual(deputy.verify(folder), 0)
        self.assertEqual(deputy.dispatch(folder), 0)
        self.conn.request.assert_called_once()
        self.assertNotIn('test-only', str(receipt))
        self.assertNotIn('ui-', str(receipt))
        path = folder/'deputy'/'result.txt'
        path.write_bytes(b'{}')
        self.assertEqual(deputy.verify(folder), 2)
        self.assertEqual(console.snapshot(folder)['deputy'], dict(status='invalid'))
        self.assertEqual(deputy.dispatch(folder), 2)
        self.conn.request.assert_called_once()

    def test_mac_client_isolated_single_shot_record(self):
        def fake(argv, **kw):
            self.assertEqual(argv[0], deepseek.HARNESS)
            self.assertEqual(argv[-6:], ['--permission-mode','read-only','--approval-policy','never','--json','-'])
            self.assertEqual(list(kw['cwd'].iterdir()), [])
            self.assertEqual(Path(argv[argv.index('--patch')+1]).read_text(), deepseek.PATCH)
            self.assertNotIn('DEEPSEEK_API_KEY', kw['env'])
            self.assertNotIn(b'ui-', kw['input'])
            events = [dict(type='session',sessionId='private-ignored'),
                      dict(type='status',phase='step_end',usage=dict(inputTokens=123,outputTokens=111,totalTokens=234)),
                      dict(type='final',reason=dict(kind='completed'),text=json.dumps(self.sample))]
            return deepseek.subprocess.CompletedProcess(argv, 0, b'\n'.join(json.dumps(x).encode() for x in events))
        with patch.object(deepseek.sys, 'platform', 'darwin'), \
                patch.object(deepseek.subprocess, 'run', side_effect=fake) as client:
            folder = self.run_once()
        client.assert_called_once()
        self.http.assert_not_called()
        self.config.assert_not_called()
        rec = read(folder/'deputy.json')
        self.assertEqual(rec['result'], self.sample)
        self.assertEqual(rec['usage']['total_tokens'], 234)
        self.assertEqual(rec['usage_check'], 'consistent')
        self.assertEqual((rec['model_source'],rec['tool_calls'],rec['client_exit'],rec['http_status']),
                         ('client_config',0,0,None))
        self.assertFalse(client.call_args.kwargs['cwd'].exists())
        self.assertEqual(deputy.verify(folder), 0)
        self.assertNotIn('private-ignored', str(rec))

    def test_mismatched_usage_is_reported_without_modifying_provider_counts(self):
        sample = dict(prompt_tokens=19, completion_tokens=8, total_tokens=42)
        result = deputy._metadata(dict(model='deepseek-flash', http_status=None, tool_calls=0,
            route=deepseek.CLIENT, model_source='client_config', client_exit=0,
            usage=sample, response_sha256='a'*64))
        self.assertEqual(result['usage_check'], 'unreconciled')
        self.assertEqual(result['usage'], sample)

    def test_mac_reject_tools_extra_final_or_failed_response(self):
        final = dict(type='final', reason=dict(kind='completed'), text='{}')
        for events in ([dict(type='tool_call'), final], [final, final],
                       [dict(type='status',phase='tool_call'), final],
                       [dict(type='status',event='tool_call'), final],
                       [final, dict(type='error')],
                       [dict(type='status',phase='step_start',toolCalls=[{'id':1}]), final],
                       [dict(final, reason=dict(kind='failed'))],
                       [dict(type='status',phase='step_end')]*2 + [final]):
            with self.assertRaises(ValueError):
                deepseek._client_answer(b'\n'.join(json.dumps(x).encode() for x in events))

    def test_offline_smoke_does_not_even_query_the_mac_configuration(self):
        with patch.dict(deepseek.os.environ, ATW_DEEPSEEK_OFFLINE='1'), \
                patch.object(deepseek.sys, 'platform', 'darwin'):
            folder = self.run_once()
        self.assertEqual(read(folder/'deputy.json')['status'], 'blocked')
        self.config.assert_not_called()
        self.http.assert_not_called()

    def test_disabled_cannot_bill(self):
        with console.Console(self.root, deepseek=False) as server:
            key = server.submit(None)
            server.worker.join(timeout=10)
            self.assertEqual(deputy.dispatch(self.root/'clone-v1'/key), 2)
        self.http.assert_not_called()

    def test_default_review_cannot_be_relabelled_as_manual(self):
        folder = self.run_once()
        path = folder/'deputy-consent.json'
        raw = path.read_bytes()
        self.assertEqual(read(path)['source'], 'paired-default')
        self.assertEqual(read(folder/'deputy.json')['review_sha256'], sha(raw))
        path.chmod(0o600)
        task = read(folder/'task.json')
        path.write_bytes(queue.canonical(queue.review_record(task, automatic=False)))
        self.assertEqual(deputy.verify(folder), 2)
        self.assertEqual(deputy.dispatch(folder), 2)
        self.conn.request.assert_called_once()

    def test_timeout_is_not_retried(self):
        self.conn.request.side_effect = TimeoutError('hidden')
        folder = self.run_once()
        self.assertEqual(read(folder/'deputy.json')['status'], 'unknown')
        self.assertEqual(deputy.dispatch(folder), 2)
        self.assertNotIn('hidden', (folder/'deputy.json').read_text())
        self.conn.request.assert_called_once()

    def test_verify_rejects_conflicting_provider_or_early_receipts(self):
        folder = self.run_once()
        original = read(folder/'deputy.json')
        response = read(folder/'deputy'/'response.json')
        for changed in (dict(model='deepseek-pro'),
                        dict(started='2001-01-01T01:00:00+00:00'),
                        dict(ended='2099-01-01T01:00:00')):
            record = dict(original, **changed)
            for path in (folder/'deputy.json', folder/'deputy'/'receipt.json'):
                put(path, record)
            put(folder/'deputy'/'response.json', dict(response, model=record['model']))
            self.assertEqual(deputy.verify(folder), 2)
        self.conn.request.assert_called_once()

    def test_service_timeout_is_ambiguous(self):
        self.reply.status = 504
        folder = self.run_once()
        self.assertEqual(read(folder/'deputy.json')['status'], 'unknown')
        self.assertEqual(deputy.dispatch(folder), 2)
        self.conn.request.assert_called_once()

    def test_wrong_step_cannot_become_review(self):
        self.answer(dict(self.sample, focus='L11'))
        folder = self.run_once()
        self.assertEqual(read(folder/'deputy.json')['status'], 'invalid')
        self.assertEqual(deputy.verify(folder), 2)
        self.assertFalse('result' in read(folder/'deputy.json'))

    def test_rejection_no_redirect_or_provider_body(self):
        self.reply.status = 302
        folder = self.run_once()
        self.reply.read.assert_not_called()
        self.conn.request.assert_called_once()
        self.assertEqual(read(folder/'deputy.json')['http_status'], 302)
        self.assertEqual(deputy.verify(folder), 2)


class ClientUsage(unittest.TestCase):
    """Read event fixtures offline, without invoking dsh or the provider."""
    def from_client(self, **counts):
        raw = b'\n'.join(json.dumps(e).encode() for e in [
            dict(type='status', phase='step_end', usage=counts),
            dict(type='final', reason={'kind':'completed'}, text='{}')])
        return deputy._metadata(deepseek._client_answer(raw))

    def test_ds8_preserves_both_cache_counters_when_reopened(self):
        # T004 anonymized client counters. No server-side billing data.
        meta = self.from_client(inputTokens=992, outputTokens=7608, cacheReadTokens=5760,
                                cacheWriteTokens=0, totalTokens=14360, unrelated='private')
        self.assertEqual(meta['usage'], dict(prompt_tokens=992, completion_tokens=7608,
                         cache_read_tokens=5760, cache_write_tokens=0, total_tokens=14360))
        self.assertEqual(meta['usage_check'], 'consistent')
        self.assertEqual(deputy._metadata(json.loads(json.dumps(meta))), meta)
        self.assertNotIn('private', json.dumps(meta))

    def test_partial_and_malformed_cache_counts_do_not_prove_a_sum(self):
        for partial in ({'cacheReadTokens':0}, {'cacheWriteTokens':0},
                        *({'cacheReadTokens':value, 'cacheWriteTokens':0}
                          for value in (True, -1, '0', 0.0, None, 10**8+1))):
            with self.subTest(partial=partial):
                meta = self.from_client(inputTokens=9, outputTokens=2, totalTokens=11, **partial)
                self.assertEqual(meta['usage_check'], 'unknown')
                self.assertEqual(deputy._metadata(meta), meta)

    def test_cache_write_is_not_optional_or_added_twice(self):
        for total, expected in ((26,'consistent'), (17,'unreconciled'), (35,'unreconciled')):
            meta = self.from_client(inputTokens=11, outputTokens=6, cacheReadTokens=4,
                                    cacheWriteTokens=5, totalTokens=total)
            self.assertEqual(meta['usage_check'], expected)
            self.assertEqual(meta['usage']['total_tokens'], total)

    def test_duplicate_cache_counter_cannot_turn_a_missing_reading_into_zero(self):
        raw = (b'{"type":"status","phase":"step_end","usage":{"inputTokens":2,'
               b'"outputTokens":3,"cacheReadTokens":null,"cacheReadTokens":0,'
               b'"cacheWriteTokens":0,"totalTokens":5}}\n'
               b'{"type":"final","reason":{"kind":"completed"},"text":"{}"}')
        with self.assertRaises(ValueError):
            deepseek._client_answer(raw)

    def test_old_calls_and_http_keep_their_original_accounting(self):
        for total, expected in ((3431,'consistent'), (9447,'unreconciled')):
            meta = self.from_client(inputTokens=607, outputTokens=2824, totalTokens=total)
            self.assertEqual(meta['usage_check'], expected)
            self.assertEqual(len(meta['usage']), 3)
        http = deputy._metadata(dict(model=deepseek.MODEL, route=deepseek.ROUTE,
            http_status=200, response_sha256='a'*64,
            usage=dict(prompt_tokens=7, completion_tokens=3, total_tokens=10,
                       cache_read_tokens=2, cache_write_tokens=0, prompt_cache_hit_tokens=2)))
        self.assertEqual(http['usage'], dict(prompt_tokens=7, completion_tokens=3, total_tokens=10))
        self.assertEqual(http['usage_check'], 'consistent')
