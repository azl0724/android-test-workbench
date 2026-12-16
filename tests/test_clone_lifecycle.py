"""Protocol tests only. No driver, network, device or private UI inputs."""
import json
from unittest import TestCase

from workbench.clone.lifecycle import Blocked, OPS, check_input, run


TOKEN = 'ATW' + 'a' * 16
ORIGINAL = '7' * 64


def proof(n):
    return dict(name=f'frame-{n:03}', xml=f'{n:064x}', png=f'{n+50:064x}')


class Port:
    session = 'first'

    def __init__(self, **changes):
        self.calls = []
        self.changes = changes

    def perform(self, op, token):
        self.calls.append(op)
        if token != TOKEN:
            raise AssertionError('invalid token')
        change = self.changes.get(op, {})
        if isinstance(change, Exception):
            raise change
        facts = {
            'home': dict(home=True, inventory=['B', 'A'], offline=True,
                         original=ORIGINAL, fixture='test.reader'),
            'add': dict(picker=True),
            'select': dict(fixture='test.reader', selected=True),
            'create': dict(clone=token, created=True),
            'visible': dict(clone=token, inventory=['B', token, 'A']),
            'launch': dict(clone=token, opened=True),
            'write': dict(clone=token, marker=token),
            'back': dict(home=True, inventory=['A', 'B', token]),
            'isolation': dict(marker_absent=True, original=ORIGINAL),
            'restart': dict(clone=token, stopped=True, process_changed=True,
                            opened=True, marker=token),
            'cleanup': dict(clone=token, inventory=['A', 'B'], restored=True, original=ORIGINAL),
        }[op]
        i = OPS.index(op) + 1
        receipt = dict(before=proof(i), after=proof(i+1), facts={'safe': True, **facts})
        if callable(change):
            change(self, receipt)
        else:
            receipt['facts'].update(change)
        return receipt


class LifecycleTests(TestCase):
    def test_single_round_never_claims_replay_or_exposes_values(self):
        port = Port()
        rows = run(port, TOKEN)
        self.assertEqual(port.calls, list(OPS))
        self.assertEqual([r['id'] for r in rows], [f'L{i:02}' for i in range(1, 12)])
        self.assertTrue(all(r['status'] == 'blocked' and r['runnable'] and r['reason']
                            and r['first']['passed'] and r['replay'] is None for r in rows))
        self.assertNotIn(TOKEN, json.dumps(rows))
        self.assertNotIn('test.reader', json.dumps(rows))

    def test_bad_token_or_session_sends_nothing(self):
        for token in ('', 'old', TOKEN + '\n', None):
            port = Port()
            self.assertTrue(all(not c['first'] for c in run(port, token)))
            self.assertEqual(port.calls, [])
        port = Port()
        port.session = ''
        self.assertIsNone(run(port, TOKEN)[0]['first'])
        self.assertEqual(port.calls, [])

    def test_ambiguous_or_unsuitable_baseline(self):
        for facts in (dict(offline=False), dict(offline=1), dict(original=''),
                      dict(inventory=[TOKEN.lower()]), dict(inventory=['A', ' A ']),
                      dict(inventory=[None]), dict(inventory=None), dict(safe='true')):
            with self.subTest(facts=facts):
                port = Port(home=facts)
                rows = run(port, TOKEN)
                self.assertEqual(port.calls, ['home'])
                self.assertTrue(all(c['status'] == 'blocked' and c['reason'] for c in rows))

    def test_explicit_policy_refusal_prevents_dispatch(self):
        for op, changes in (('add', Blocked('禁止授权')), ('select', {'safe': False}),
                            ('create', {'blocked': '涉及支付'}), ('create', Blocked('禁止发送'))):
            port = Port(**{op: changes})
            rows = run(port, TOKEN)
            self.assertEqual(rows[OPS.index(op)]['status'], 'blocked')
            self.assertEqual(port.calls[-1], op)
        port = Port(select=dict(fixture='other'))
        self.assertEqual(run(port, TOKEN)[2]['status'], 'failed')
        self.assertNotIn('create', port.calls)

    def test_lost_create_reply_observe_and_clean_only_exact_delta(self):
        port = Port(create=TimeoutError('private driver message'))
        rows = run(port, TOKEN)
        self.assertEqual(port.calls, ['home', 'add', 'select', 'create', 'visible', 'cleanup'])
        self.assertIsNone(rows[3]['first'])
        self.assertTrue(rows[4]['first']['passed'] and rows[10]['first']['passed'])
        self.assertNotIn('private driver message', json.dumps(rows))
        port = Port(create=TimeoutError(), visible=TimeoutError())
        rows = run(port, TOKEN)
        self.assertEqual(port.calls[-1], 'visible')
        self.assertIn('禁止删除', rows[10]['reason'])

    def test_no_launch_or_delete_without_ownership(self):
        for changes in (dict(inventory=['A', TOKEN]), dict(inventory=['A', 'B', TOKEN, TOKEN]),
                        dict(inventory=['A', 'B', TOKEN, 'other']), dict(clone='A'),
                        dict(safe=False), dict(inventory=['A', 'B'])):
            port = Port(visible=changes)
            rows = run(port, TOKEN)
            self.assertFalse(rows[4]['first']['passed'])
            self.assertEqual(port.calls[-1], 'visible')
            self.assertIn('禁止删除', rows[-1]['reason'])

    def test_no_writes_to_a_different_target(self):
        port = Port(launch=dict(clone='A'))
        self.assertEqual(run(port, TOKEN)[5]['status'], 'failed')
        self.assertNotIn('write', port.calls)
        self.assertEqual(port.calls[-1], 'cleanup')

    def test_post_create_failures_preserve_assertion_and_attempt_cleanup_once(self):
        failures = (('write', {'marker': 'stale'}), ('back', {'home': False}),
                    ('isolation', {'original': 'different'}), ('isolation', {'marker_absent': False}),
                    ('restart', {'clone': 'other'}), ('restart', {'opened': False}),
                    ('restart', {'marker': ''}), ('restart', {'stopped': False}),
                    ('restart', {'process_changed': False}))
        for op, change in failures:
            with self.subTest(op=op, change=change):
                port = Port(**{op: change})
                cases = run(port, TOKEN)
                self.assertEqual(cases[OPS.index(op)]['status'], 'failed')
                self.assertEqual(port.calls, list(OPS[:OPS.index(op)+1]) + ['cleanup'])
                self.assertTrue(cases[-1]['first']['passed'])

    def test_unknown_write_and_cleanup_never_retried(self):
        port = Port(write=TimeoutError(), cleanup=TimeoutError())
        rows = run(port, TOKEN)
        self.assertEqual(port.calls[-2:], ['write', 'cleanup'])
        self.assertEqual(port.calls.count('write'), 1)
        self.assertIsNone(rows[-1]['first'])
        self.assertIn('未重发', rows[-1]['reason'])

    def test_cleanup_must_restore_entire_baseline(self):
        for change in (dict(original='changed'), dict(inventory=['A']), dict(restored=False),
                       dict(clone='A'), dict(inventory=['A', 'B', TOKEN])):
            port = Port(cleanup=change)
            result = run(port, TOKEN)[-1]
            self.assertEqual(result['status'], 'failed')
            self.assertFalse(result['first']['passed'])
            self.assertEqual(port.calls.count('cleanup'), 1)

    def test_missing_process_proof_is_blocked(self):
        port = Port(restart=lambda p, r: r['facts'].pop('process_changed'))
        result = run(port, TOKEN)[9]
        self.assertEqual(result['status'], 'blocked')
        self.assertIn('缺少', result['reason'])

    def test_session_change_does_not_authorize_further_actions(self):
        port = Port(launch=lambda p, r: setattr(p, 'session', 'other'))
        rows = run(port, TOKEN)
        self.assertEqual(port.calls[-1], 'launch')
        self.assertIsNone(rows[5]['first'])
        self.assertIsNone(rows[-1]['first'])

    def test_malformed_or_reused_proof_never_passes(self):
        for mutation in (lambda p, r: r['after'].update(xml='bad'),
                         lambda p, r: r['before'].update(name='../outside'),
                         lambda p, r: r.update(after=r['before']),
                         lambda p, r: r.update(after=proof(1)),
                         lambda p, r: r['before'].update(xml='f' * 64)):
            port = Port(visible=mutation)
            self.assertIsNone(run(port, TOKEN)[4]['first'])
            self.assertEqual(port.calls[-1], 'visible')

    def test_scoped_inputs_only(self):
        options = dict(token=TOKEN, fixture='test.reader', scoped=True, reversible=True)
        for kind in ('search', 'option', 'marker'):
            check_input(kind, TOKEN, **options)
        check_input('search', 'test.reader', **options)
        for kind, value in (('account', TOKEN), ('send', TOKEN), ('pay', TOKEN),
                            ('grant', TOKEN), ('option', 'test.reader'), ('search', 'other')):
            with self.assertRaises(Blocked):
                check_input(kind, value, **options)
        for flag in ('scoped', 'reversible'):
            with self.assertRaises(Blocked):
                check_input('search', TOKEN, **{**options, flag: False})
