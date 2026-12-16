"""Synthetic local traces only. No driver, device, existing runs or model."""
import base64
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from workbench.blind.common import manifest, put, read, sha
from workbench.blind.device import CAPTURE_REASONS, OutsideTarget
from workbench.blind.engine import Engine, Stopped, UnknownAction, blank, seal
from workbench.blind.report import HEADER, report
from workbench.blind.screen import navigation_view
from workbench.blind.verify import verify

PKG = 'org.example.preview'
TARGET = dict(package=PKG, app_version='1', model='synthetic')
PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=')


class Fixture:
    scoped = True
    package = PKG

    def __init__(self, labels, receipts):
        self.labels, self.receipts = labels, receipts
        self.page = 0

    def observe(self, launching=False):
        xml = (f'<hierarchy><node package="{PKG}" class="Button" clickable="true" '
               f'enabled="true" text="{self.labels[self.page]}"/></hierarchy>')
        return navigation_view(xml, PKG, PKG), xml.encode(), PNG, PKG

    def operate(self, operation, current):
        kind = operation if isinstance(operation, str) else operation['kind']
        self.receipts.append(dict(action=kind, sent_at='fixture', ended_at='fixture', acknowledged=True))
        self.page = 0 if kind == 'launch' else self.page + 1
        if kind == 'scroll':
            self.receipts[-1]['can_scroll_more'] = False
            return False


class Evidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / ('ex-' + '1'*16)
        self.folder.mkdir()

    def build(self, labels=('菜单', '帮助', '支付'), second=None, result=('completed', 0),
              phone=Fixture):
        root = self.folder
        config = manifest()
        self.task = dict(id=root.name, key=root.name, origin='console', profile='explore',
                         package=PKG, queued=10, status='queued', exit_code=2, retest_of=None,
                         manifest=config, revision='checkout', commit='checkout',
                         build=config['build'], operator_sha256='0'*64)
        put(root/'submission.json', self.task)
        self.task.update(target=TARGET, status=result[0], exit_code=result[1], worker_exit=0,
                         cleanup='confirmed', submission_sha256=sha((root/'submission.json').read_bytes()))
        run = self.run_data = blank()
        receipts = []
        Engine(root, run, phone(labels, receipts), lambda: None).discover()
        run['sessions'].append(dict(phase='自主探索', alias='one', cleanup='confirmed'))
        plan = seal(root, run, TARGET)
        if any(c['runnable'] for c in plan['cases']):
            Engine(root, run, phone(second or labels, receipts), lambda: None).replay(plan)
            run['sessions'].append(dict(phase='独立复测', alias='two', cleanup='confirmed'))
        run['phase'] = '完成'
        put(root/'session.private.json', dict(closed=True))
        put(root/'actions.json', receipts)
        put(root/'inputs.json', dict(modules=['workbench.blind.engine'], opened=[],
                                    flow_files=[], target_rules=[], denied=[]))
        self.export(run)
        return verify(root)

    def export(self, run):
        put(self.folder/'run.json', run)
        report(self.folder, self.task, run)
        put(self.folder/'task.json', self.task)

    def test_outputs_link_navigation_only_and_explain_the_gap(self):
        summary = self.build()
        self.assertTrue(summary['minimum_met'])
        self.assertEqual((summary['passed'], summary['uncovered']), (2, 1))
        data = read(self.folder/'cases.json')
        self.assertEqual(data['cases'], read(self.folder/'frozen.json')['cases'])
        with ZipFile(self.folder/'features.xlsx') as archive:
            doc = ET.fromstring(archive.read('xl/worksheets/sheet1.xml'))
        rows = [[v.text or '' for v in r.findall('.//{*}t')] for r in doc.findall('.//{*}row')]
        self.assertEqual(rows[0], HEADER)
        self.assertEqual([r[0] for r in rows[1:]], list(data['results']))
        self.assertEqual(rows[2][5], '启动 → 菜单 → 帮助')
        self.assertEqual(rows[2][8:10], ['业务未验证', '导航一致'])
        self.assertEqual(data['results']['F0002']['status'], 'matched')
        self.assertEqual(data['results']['F0002']['business'], 'unverified')
        self.assertTrue(rows[3][-1])
        self.assertEqual(rows[3][-1], data['results']['F0003']['reason'])
        html = (self.folder/'report.html').read_text()
        for value in ('导航一致 2', '业务未验证', 'F0001', 'F0002', 'F0003', rows[3][-1]):
            self.assertIn(value, html)
        self.assertNotIn('已验证', html)

    def test_rebuilt_exports_cannot_hide_a_blocked_capture_in_a_successful_run(self):
        self.assertTrue(self.build()['minimum_met'])
        reason = CAPTURE_REASONS['post_barrier']
        for item in (dict(phase='受阻'), dict(error=reason), dict(end=reason),
                     dict(capture_code='post_barrier'), dict(observation_retries_sha256='f'*64),
                     dict(capture_code='post_barrier', phase='受阻', end=reason, error=reason)):
            with self.subTest(fields=list(item)):
                self.export(dict(self.run_data, **item))
                with self.assertRaises(RuntimeError):
                    verify(self.folder)

    def test_drift_keys_cannot_be_duplicated_or_move_outside_launch(self):
        self.build()
        run = self.run_data
        run['events'][0].update(resampled=True, drift_checks=[['text']])
        self.export(run)
        self.assertTrue(verify(self.folder)['minimum_met'])
        path = self.folder / 'run.json'
        raw = path.read_bytes().replace(b'"drift_checks":', b'"drift_checks":[["secret"]],"drift_checks":')
        put(path, raw)
        self.task['artifacts']['run.json'] = sha(raw)
        put(self.folder/'task.json', self.task)
        with self.assertRaises(RuntimeError):
            verify(self.folder)
        for obj in (run, self.task, run['frames'][0]):
            obj['drift_checks'] = [['shape']]
            self.export(run)
            with self.assertRaises(RuntimeError):
                verify(self.folder)
            obj.pop('drift_checks')
        self.export(run)
        receipts = self.folder / 'actions.json'
        put(receipts, receipts.read_bytes().replace(b'{', b'{"drift_checks":[["secret"]],', 1))
        with self.assertRaises(RuntimeError):
            verify(self.folder)

    def test_drift_keys_cannot_be_copied_to_auxiliary_records(self):
        self.build()
        for name in ('submission.json', 'session.private.json', 'cases.json', 'inputs.json', 'frozen.json'):
            with self.subTest(name=name):
                path = self.folder / name
                saved = path.read_bytes()
                task = deepcopy(self.task)
                put(path, dict(read(path), extra={'drift_checks':[['unknown']]}))
                digest = sha(path.read_bytes())
                if name == 'submission.json':
                    task['submission_sha256'] = digest
                if name in task['artifacts']:
                    task['artifacts'][name] = digest
                put(self.folder/'task.json', task)
                with self.assertRaisesRegex(RuntimeError, '附属证据'):
                    verify(self.folder)
                put(path, saved)
                put(self.folder/'task.json', self.task)
        self.assertTrue(verify(self.folder)['minimum_met'])

    def test_transport_retries_bound_to_distinct_non_resampled_frames(self):
        self.build()
        run = self.run_data
        path = self.folder/'observation-retries.json'
        actions = read(self.folder/'actions.json')
        def stamp(second):
            return f'2026-01-01T00:00:{second:02d}.000+00:00'
        for i, frame in enumerate(run['frames']):
            frame['at'] = stamp(i * 5 + 4)
        for i in range(2):
            actions[i]['ended_at'] = stamp(i * 5)
        put(self.folder/'actions.json', actions)
        rows = [dict(at=stamp(i * 5 + 2), error='TimeoutError', message='') for i in range(2)]
        put(path, rows)
        self.export(run)
        with self.assertRaisesRegex(RuntimeError, '重试'):
            verify(self.folder)
        def bind(data):
            put(path, data)
            run['observation_retries_sha256'] = sha(path.read_bytes())
            self.export(run)
        bind(rows)
        self.assertTrue(verify(self.folder)['minimum_met'])
        for bad in ([rows[0]] * 3, [dict(rows[0], message='private')], [dict(rows[0], at=stamp(1))]):
            bind(bad)
            with self.assertRaisesRegex(RuntimeError, '重试'):
                verify(self.folder)
        run['events'][0]['resampled'] = True
        bind(rows)
        with self.assertRaisesRegex(RuntimeError, '重试'):
            verify(self.folder)

    def test_recomputed_hashes_and_reports_cannot_accept_undecodable_screenshot(self):
        self.assertTrue(self.build()['minimum_met'])
        frame = self.run_data['frames'][0]
        invalid = PNG[:8] + b'IEND'
        (self.folder/(frame['name'] + '.png')).write_bytes(invalid)
        frame['png'] = sha(invalid)
        self.export(self.run_data)
        with self.assertRaisesRegex(RuntimeError, '现场证据'):
            verify(self.folder)

    def test_no_runnable_case_does_not_require_second_session(self):
        summary = self.build(labels=('发送',), result=('insufficient', 2))
        self.assertEqual((summary['passed'], summary['uncovered']), (0, 1))
        self.assertFalse(summary['minimum_met'])

    def test_changed_page_is_a_navigation_difference(self):
        summary = self.build(second=('菜单', '帮助', '发送'), result=('failed', 1))
        self.assertFalse(summary['minimum_met'])
        self.assertEqual(summary['failed'], 1)
        self.assertEqual(read(self.folder/'cases.json')['results']['F0002']['status'], 'different')
        self.assertTrue(self.run_data['events'][-1]['matched'])
        self.assertEqual(self.run_data['events'][-1]['stage'], '恢复首屏')
        self.task.update(status='completed', exit_code=0)
        self.export(self.run_data)
        with self.assertRaisesRegex(RuntimeError, '终态与导航复测结果不一致'):
            verify(self.folder)

    def test_changed_scroll_stops_before_tap_and_return_does_not_repair_failure(self):
        class ListPhone(Fixture):
            def observe(self, launching=False):
                if self.page != 1:
                    return super().observe(launching)
                xml = (f'<hierarchy><node package="{PKG}" class="ListView" '
                       'scrollable="true" enabled="true"/></hierarchy>')
                return navigation_view(xml, PKG, PKG), xml.encode(), PNG, PKG

        summary = self.build(('菜单', '', '帮助', '支付'), ('菜单', '', '关于', '支付'),
                             ('failed', 1), ListPhone)
        self.assertEqual((summary['failed'], summary['minimum_met']), (1, False))
        run = self.run_data
        last_case = [e['kind'] for e in run['events'] if e['stage'] == 'C0003']
        self.assertEqual(last_case, ['launch', 'tap', 'scroll'])
        self.assertTrue(run['events'][-1]['matched'])
        self.assertEqual(run['events'][-1]['stage'], '恢复首屏')
        result = read(self.folder/'cases.json')['results']['F0003']
        self.assertEqual(result['status'], 'different')
        self.assertNotIn(run['events'][-1]['after'], result['proof'])
        self.assertNotEqual(result['actual'], result['expected'])
        run['events'][-1]['matched'] = False
        self.export(run)
        with self.assertRaisesRegex(RuntimeError, '恢复首屏'):
            verify(self.folder)

    def scroll_fixture(self, *, still_more=False, changed=False, moved=False, panel=False):
        class ScrollPhone(Fixture):
            def observe(self, launching=False):
                if self.page not in (1, 9):
                    return super().observe(launching)
                suffix = 'second' if moved and self.page == 9 else 'list'
                active = 'B' if panel and self.page == 9 else 'A'
                panels = ''.join(
                    f'<node package="{PKG}" resource-id="panel_{name}">'
                    f'<node package="{PKG}" class="ListView" resource-id="{suffix}" '
                    f'scrollable="{str(name == active).lower()}" enabled="true"/></node>'
                    for name in ('A', 'B'))
                xml = (f'<hierarchy>{panels}'
                       f'<node package="{PKG}" class="TextView" text="{self.page}"/></hierarchy>')
                return navigation_view(xml, PKG, PKG), xml.encode(), PNG, PKG

            def operate(self, operation, current):
                prior = self.page
                result = super().operate(operation, current)
                if result is not None and self.labels[1] == 'replay':
                    self.page = 9 if prior == 1 else 2
                    more = self.page == 9 or still_more
                    self.receipts[-1]['can_scroll_more'] = more
                    return more
                return result

        status = ('failed', 1) if still_more or changed or moved or panel else ('completed', 0)
        return self.build(('菜单', 'sample', '帮助', '支付'),
                          ('菜单', 'replay', '关于' if changed else '帮助', '支付'), status, ScrollPhone)

    def test_replay_can_finish_one_confirmed_short_scroll(self):
        summary = self.scroll_fixture()
        self.assertTrue(summary['minimum_met'])
        run = self.run_data
        tail = [e for e in run['events'] if e['stage']=='C0003']
        self.assertEqual([e['kind'] for e in tail], ['launch','tap','scroll','scroll','tap'])
        self.assertIs(tail[2]['can_scroll_more'], True)
        self.assertIs(tail[3]['can_scroll_more'], False)
        self.assertTrue(tail[3]['continuation'])
        frozen = next(c for c in read(self.folder/'frozen.json')['cases'] if c['feature'] == 'F0003')
        self.assertIn('继续滚动', (self.folder/'report.html').read_text())
        self.assertIs(frozen['path'][1]['can_scroll_more'], False)
        self.assertEqual(len(frozen['path']), 3)
        report_case = read(self.folder/'cases.json')['results']['F0003']
        self.assertIn(tail[3]['after'], report_case['proof'])
        self.assertEqual(report_case['status'], 'matched')
        for flag, value in (('continuation', False), ('can_scroll_more', 0), ('entry_key','altered'),
                            ('container', 'altered')):
            new = deepcopy(run)
            extra = next(e for e in new['events'] if e.get('continuation'))
            extra[flag] = value
            self.export(new)
            with self.assertRaises(RuntimeError):
                verify(self.folder)
        self.export(run)
        actions = read(self.folder/'actions.json')
        i = next(i for i,e in enumerate(run['events']) if e.get('continuation'))
        actions[i]['can_scroll_more'] = True
        put(self.folder/'actions.json', actions)
        with self.assertRaises(RuntimeError):
            verify(self.folder)

    def test_different_container_never_gets_second_gesture(self):
        self.assertEqual(self.scroll_fixture(moved=True)['failed'], 1)
        case = [e['kind'] for e in self.run_data['events'] if e['stage']=='C0003']
        self.assertEqual(case, ['launch','tap','scroll'])

    def test_same_list_id_in_another_panel_is_not_a_continuation(self):
        self.assertEqual(self.scroll_fixture(panel=True)['failed'], 1)
        case = [e['kind'] for e in self.run_data['events'] if e['stage']=='C0003']
        self.assertEqual(case, ['launch','tap','scroll'])

    def test_still_not_at_end_must_stop_without_tap(self):
        self.assertEqual(self.scroll_fixture(still_more=True)['failed'], 1)
        case = [e['kind'] for e in self.run_data['events'] if e['stage']=='C0003']
        self.assertEqual(case, ['launch','tap','scroll','scroll'])

    def test_reaching_end_with_wrong_state_never_releases_tap(self):
        self.assertEqual(self.scroll_fixture(changed=True)['failed'], 1)
        case = [e['kind'] for e in self.run_data['events'] if e['stage']=='C0003']
        self.assertEqual(case, ['launch','tap','scroll','scroll'])

    def test_malformed_driver_scroll_receipt_is_not_a_confirmation(self):
        from unittest.mock import patch
        from workbench.blind.device import Phone
        phone = Phone(self.folder, interpreter=navigation_view)
        for value in (None, 0, 'false', {}, True, False):
            with patch.object(phone, 'cmd', return_value=value):
                if type(value) is bool:
                    self.assertIs(phone.action('scroll', '/execute/sync', {}), value)
                else:
                    with self.assertRaises(RuntimeError):
                        phone.action('scroll', '/execute/sync', {})
            latest = read(self.folder/'actions.json')[-1]
            self.assertEqual('acknowledged' in latest, type(value) is bool)
            self.assertEqual('can_scroll_more' in latest, type(value) is bool)

    def test_no_extra_command_after_stop_unsafe_capture_or_unknown_action(self):
        labels = ('菜单', '帮助', '支付')
        original = blank()
        Engine(self.folder, original, Fixture(labels, []), lambda: None).discover()
        plan = seal(self.folder, original, TARGET)
        for cause, error in [('stop', Stopped), ('foreign', OutsideTarget),
                             ('barrier', OutsideTarget), ('uncertain', UnknownAction)]:
            with self.subTest(cause=cause):
                run, receipts = deepcopy(original), []

                class BlockedPhone(Fixture):
                    def observe(self, launching=False):
                        screen, xml, png, front = super().observe(launching)
                        if run['phase'] == '恢复首屏':
                            if cause == 'foreign':
                                front = 'other.app'
                            if cause == 'barrier':
                                screen.barrier = '需要授权'
                        return screen, xml, png, front

                    def operate(self, operation, current):
                        super().operate(operation, current)
                        if cause == 'uncertain' and self.page == 2:
                            raise TimeoutError()

                def guard():
                    if cause == 'stop' and run['phase'] == '恢复首屏':
                        raise Stopped()

                second = BlockedPhone(('菜单', '帮助', '关于'), receipts)
                with self.assertRaises(error):
                    Engine(self.folder, run, second, guard).replay(plan)
                self.assertEqual([r['action'] for r in receipts], ['launch', 'tap', 'launch', 'tap', 'tap'])
                self.assertFalse(any(e['stage'] == '恢复首屏' for e in run['events']))

    def test_home_return_is_separate_from_navigation_and_cases(self):
        summary = self.build()
        run = self.run_data
        event = run['events'][-1]
        self.assertEqual((summary['actions'], run['actions'], summary['passed']), (3, 3, 2))
        self.assertEqual((event['stage'], event['kind'], event['matched']), ('恢复首屏', 'launch', True))
        self.assertEqual(event['before'], run['frames'][-2]['name'])
        self.assertEqual(event['after'], run['frames'][-1]['name'])
        self.assertEqual(event['target'], run['frames'][0]['state'])
        self.assertEqual(run['frames'][-1]['page'], run['frames'][0]['page'])
        for result in read(self.folder/'cases.json')['results'].values():
            self.assertTrue({event['before'], event['after']}.isdisjoint(result.get('proof', [])))

    def test_removed_home_return_with_rebuilt_exports_is_rejected(self):
        self.build()
        run = self.run_data
        run['events'].pop()
        for _ in range(2):
            name = run['frames'].pop()['name']
            for ext in ('.xml', '.png'):
                (self.folder/(name+ext)).unlink()
        put(self.folder/'actions.json', read(self.folder/'actions.json')[:-1])
        self.export(run)
        with self.assertRaisesRegex(RuntimeError, '恢复首屏'):
            verify(self.folder)

    def test_forged_home_return_with_rebuilt_exports_is_rejected(self):
        self.build()
        for key, value in (('matched', False), ('expected', {}), ('stage', '探索')):
            with self.subTest(key=key):
                run = deepcopy(self.run_data)
                run['events'][-1][key] = value
                self.export(run)
                with self.assertRaisesRegex(RuntimeError, '恢复首屏'):
                    verify(self.folder)
        # Replace even the final XML and event target consistently with the leaf.
        run = deepcopy(self.run_data)
        leaf, final = run['frames'][-2:]
        put(self.folder/(final['name']+'.xml'), read(self.folder/(leaf['name']+'.xml')))
        final.update(leaf, name=final['name'])
        run['events'][-1]['target'] = final['state']
        self.export(run)
        with self.assertRaisesRegex(RuntimeError, '恢复首屏'):
            verify(self.folder)

    def test_return_checks_first_state_even_if_leaf_is_already_home(self):
        labels = ('菜单', '帮助', '支付')
        run, receipts = blank(), []
        Engine(self.folder, run, Fixture(labels, receipts), lambda: None).discover()
        plan = seal(self.folder, run, TARGET)

        class Resumed(Fixture):
            def observe(self, launching=False):
                # Once the last assertion is recorded, the app goes home itself.
                if self.page == 2 and not launching and run['phase'] == '恢复首屏':
                    self.page = 0
                return super().observe(launching)

            def operate(self, operation, current):
                super().operate(operation, current)
                if run['phase'] == '恢复首屏':
                    self.page = 1  # The cold launch itself reopened a different state.

        with self.assertRaisesRegex(RuntimeError, '与首次启动不一致'):
            Engine(self.folder, run, Resumed(labels, receipts), lambda: None).replay(plan)
        final = run['events'][-1]
        self.assertEqual(final['source'], run['frames'][0]['state'])
        self.assertEqual(receipts[-1]['action'], 'launch')
        self.assertFalse(final['matched'])
        self.assertEqual(final['error'], run['end'])

    def test_recomputed_hashes_do_not_replace_assertions(self):
        self.build()
        for field in ('duplicate_session', 'cleanup', 'proof', 'after', 'actual', 'no_replay'):
            with self.subTest(field=field):
                run = deepcopy(self.run_data)
                row = run['entries'][0]
                if field == 'duplicate_session':
                    run['sessions'][1]['alias'] = 'one'
                elif field == 'cleanup':
                    run['sessions'][0]['cleanup'] = 'unknown'
                elif field == 'proof':
                    row['replay']['proof'] = row['proof']
                elif field == 'after':
                    run['events'][-1]['after'] = run['events'][1]['after']
                elif field == 'actual':
                    row['replay']['actual'] = row['from']
                else:
                    del row['replay']
                self.export(run)
                with self.assertRaises(RuntimeError):
                    verify(self.folder)

    def test_report_must_reproduce_even_if_digest_replaced(self):
        self.build()
        path = self.folder/'report.html'
        path.write_text(path.read_text().replace('业务未验证', '业务通过'))
        self.task['artifacts']['report.html'] = sha(path.read_bytes())
        put(self.folder/'task.json', self.task)
        with self.assertRaises(RuntimeError):
            verify(self.folder)

    def test_mismatched_package_or_unacknowledged_action_is_rejected(self):
        self.build()
        task = dict(self.task, package='org.other.app')
        put(self.folder/'task.json', task)
        with self.assertRaises(RuntimeError):
            verify(self.folder)
        put(self.folder/'task.json', self.task)
        receipts = read(self.folder/'actions.json')
        receipts[-1]['acknowledged'] = False
        put(self.folder/'actions.json', receipts)
        with self.assertRaises(RuntimeError):
            verify(self.folder)
