"""Synthetic adapter tests. No device, fixture installation, or historical results."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import os
import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET

from workbench.clone import paired_port as pp, pair_verify
from workbench.clone.lifecycle import Blocked, run

TOKEN = 'ATW' + 'a' * 16
NAME = pp.LABEL + '(1)'
OLD_LABEL = 'ATW Probe'
OLD_PACKAGE = 'dev.workbench.fixture.cloneprobe'


TIMEOUT = ("500 unknown error: Could not retrieve the currently focused package and activity. "
           "Original error: Error executing adbExec. Original error: "
           "'Command '/test/adb -P 5037 -s synthetic shell dumpsys window displays' "
           "timed out after 20000ms'. Try to increase the 20000ms adb execution "
           "timeout represented by 'adbExecTimeout' capability")


def diagnostic(text=TIMEOUT):
    prefix = '500 unknown error: '
    if not text.startswith(prefix):
        return pp.RemoteError(text)
    return pp.RemoteError.from_response(500, {'error':'unknown error', 'message':text[len(prefix):]})


def node(key='', text='', *children, role='TextView', enabled=True, package=pp.HOST):
    n = ET.Element('node', {'package': package, 'class': 'android.widget.' + role,
                   'text': text, 'resource-id': key, 'enabled': str(enabled).lower(),
                   'clickable': 'true' if role == 'Button' else 'false'})
    n.extend(children)
    return n


def screen(*children):
    return [item for n in children for item in n.iter()]


def card(name, task=False):
    label = node(pp.NAME, name)
    if task:
        action = node(pp.H+'tv_btn', '停止', role='Button')
        return node(pp.H+'ll_main', '', node('', '', label), action, role='LinearLayout')
    icon = node(pp.H+'iv_logo', role='ImageView')
    icon.attrib.update({'clickable': 'true', 'long-clickable': 'true'})
    return node(pp.H+'ll_main', '', node('', '', icon, role='FrameLayout'), label,
                role='LinearLayout')


def config():
    ok = node(pp.H+'tv_btn_ok', '克隆')
    ok.set('clickable', 'true')
    return screen(node(pp.H+'et_name', NAME, role='EditText'), node('', '名称'),
                  node('', '图标'), node(pp.H+'iv_btn_clear_name'), node(pp.H+'iv_icon'),
                  node(pp.H+'tv_btn_select_icon', '选择图标'), ok)


def menu():
    item = node(pp.H+'ll_btn_delete', '', node('', '删除'), role='LinearLayout')
    item.set('clickable', 'true')
    return screen(node(pp.H+'fl_main', '', node(pp.H+'iv_logo'), node(pp.H+'ll_menu', '', item)))


def dialog(changed=False):
    msg = '删除全部分身' if changed else '这将删除CloneApp中应用的所有数据,并且无法恢复。'
    cancel = node(pp.H+'tv_btn_cancel', '取消')
    ok = node(pp.H+'tv_btn_del', '删除')
    for n in (ok, cancel):
        n.set('clickable', 'true')
    buttons = node('', '', cancel, ok, role='RelativeLayout')
    return screen(node('', '', node('', '警告'), node('', msg), buttons, role='LinearLayout'))


def home(*items):
    return screen(node(pp.ADD, role='Button'), node(pp.H + 'btn_menu', role='Button'),
                  *(card(x) for x in items))


def fixture(pid, marker='EMPTY', status='READY', entered='', package=pp.HOST):
    fields = [node(pp.P + key, text, role=role, enabled=enabled, package=package)
              for key, text, role, enabled in [
                  ('process_id', pid * 32, 'TextView', True),
                  ('marker', marker, 'TextView', True),
                  ('status', status, 'TextView', True),
                  ('input', entered, 'EditText', True),
                  ('save', 'Save', 'Button', marker == 'EMPTY'),
                  ('clear_marker', 'Clear matching test marker', 'Button',
                   status == 'READY' and marker != 'EMPTY')]]
    return screen(node('', '', *fields, role='LinearLayout', package=package))


class Replay(pp.PairedPort):
    """Feed deterministic frames through the real lifecycle and state machine."""

    def __init__(self, folder, *, stale=False, changed=False, lost=False,
                 existing=('other',), running=()):
        phone = Mock(folder=folder, details={'session_alias': 'test'})
        super().__init__(phone, None, Mock())
        phone.front.side_effect = lambda: self.view.front
        self.events = []
        self.targets = []
        self.existing = existing
        self.running = running
        self.marker = 'ATW' + 'b' * 16 if stale else 'EMPTY'
        self.changed, self.lost = changed, lost
        self.frames = 0
        self.page = home(*existing)

    def _sample(self, package=pp.HOST):
        self.view = SimpleNamespace(front=package)
        self.ns = self.page
        self.frames += 1
        self.proof = dict(name=str(self.frames), xml='0' * 64, png='1' * 64)
        return self.ns

    def _activate(self, package):
        self.page = (fixture('1', package=pp.PROBE) if package == pp.PROBE
                     else home(*self.existing, NAME) if self._owned else home(*self.existing))
        return self._sample(package)

    def _return(self):
        self.page = home(*self.existing, NAME) if self._owned else home(*self.existing)
        self._sample()

    def _act(self, n, mode='tap', value=None):
        key = n.get('resource-id')
        self.events.append(key)
        if key == pp.ADD:
            row = node('', '', node(pp.NAME, pp.LABEL), node(pp.H+'iv_icon'),
                       node(pp.H+'iv_btn', role='Button'))
            self.page = screen(node('', '选择应用程序'), node('', '', row, role='RecyclerView'))
        elif key == pp.P + 'input':
            self.page = fixture('3' if self._saved else '2', self.marker, entered=value)
        elif key == pp.P + 'save':
            self.marker = TOKEN
            self.page = fixture('2', TOKEN, 'SAVED', TOKEN)
        elif key == pp.H + 'btn_menu':
            self.page = screen(node(pp.H + 'll_task', '任务管理'))
        elif key == pp.H + 'll_task':
            active = self.running + ((NAME,) if self._owned else ())
            self.page = self.task_page(active)
        else:
            raise AssertionError(key)
        self._sample()

    @staticmethod
    def task_page(active):
        rows = [card(name, True) for name in active] or [node('', '暂无任务')]
        return screen(node('', '任务管理'), *rows)

    def _click(self, n, action, row=None, long=False):
        self.events.append(action)
        if action in ('select', 'open_clone', 'stop', 'long_press'):
            owner = pp.by_id(list(row.iter()), pp.NAME).get('text')
            self.targets.append((action, owner, n in row.iter() and row in self.ns))
        if action == 'select':
            self.page = config()
        elif action == 'create':
            self.dirty = True
            self.page = home(*self.existing, NAME)
            if self.lost:
                raise TimeoutError()
        elif action == 'open_clone':
            self.page = fixture('3' if self._saved else '2', self.marker)
        elif action == 'stop':
            self.page = self.task_page(self.running)
        elif action == 'clear_marker':
            self.page = fixture('3', status='CLEARED')
        elif action == 'long_press':
            self.page = menu()
        elif action == 'delete':
            self.page = dialog(self.changed)
        elif action == 'confirm_delete':
            self.page = home(*self.existing)
        else:
            raise AssertionError(action)
        self._sample()


class PairedTests(unittest.TestCase):
    def execute(self, **options):
        with TemporaryDirectory() as tmp, patch.object(pp.picker_scan, 'scan',
                side_effect=[('other',), (pp.LABEL, 'other')]), patch.object(
                pp.picker_scan, 'choose', side_effect=lambda port, *args:
                pp.by_id(port.ns, pp.H + 'iv_btn')):
            port = Replay(Path(tmp), **options)
            cases = run(port, TOKEN)
            return port, cases

    def test_complete(self):
        port, cases = self.execute()
        self.assertEqual([c['reason'] for c in cases if not (c['first'] or {}).get('passed')], [])
        self.assertFalse(port.dirty or port.input_dirty)
        port.fixture.install.assert_called_once_with()
        self.assertEqual(port.clone_name, NAME)
        keys = ['running', 'stopped', 'reopened', 'cleared', 'removed', 'final_original', 'final_home']
        frames = [int(port.witnesses[k]['name']) for k in keys]
        self.assertEqual(frames, sorted(set(frames)))
        with self.assertRaises(Blocked):
            port.perform('cleanup', TOKEN)

    def test_old_probe_card_and_task_remain_untouched_for_entire_run(self):
        self.assertEqual((pp.PROBE, pp.LABEL), ('dev.workbench.fixture.probev03', 'ATW V03 Probe'))
        prior = (OLD_LABEL, OLD_LABEL+'(1)', 'other')
        port, cases = self.execute(existing=prior, running=(OLD_LABEL,))
        self.assertEqual(sum(bool((c['first'] or {}).get('passed')) for c in cases), 11)
        self.assertEqual(port.targets, [('select', pp.LABEL, True), ('open_clone', NAME, True),
                                        ('stop', NAME, True), ('open_clone', NAME, True),
                                        ('long_press', NAME, True)])
        self.assertEqual(port.events.count('delete'), 1)
        self.assertEqual(port.events.count('confirm_delete'), 1)
        self.assertEqual(port.inventory, sorted(prior))
        self.assertEqual(port.initial_tasks, [OLD_LABEL])
        self.assertEqual(pp.home(port.ns), sorted(prior))
        self.assertFalse(port.dirty or port.input_dirty)

    def test_current_probe_collision_blocks_before_any_action(self):
        for occupied in ('ATW V03 Probe', 'ATW V03 Probe(1)', 'atw v03 probe(2)',
                         'ＡＴＷ Ｖ０３ Ｐｒｏｂｅ（１）', 'ATW V03 Probe copy', 'ATW  V03 Probe'):
            with self.subTest(occupied=occupied):
                port, cases = self.execute(existing=(OLD_LABEL, occupied))
                self.assertEqual(cases[0]['status'], 'blocked')
                self.assertIn('同名或近似', cases[0]['reason'])
                self.assertEqual(port.events, [])
                port.fixture.install.assert_not_called()
                self.assertTrue(all(c['first'] is None for c in cases[1:]))
                self.assertFalse(port.dirty or port.input_dirty)

    def test_open_and_delete_require_all_prior_cards_and_only_one_new_card(self):
        for names in ((OLD_LABEL, 'other'), ('other', NAME), (OLD_LABEL, 'other', 'ATW Probe(1)'),
                      (OLD_LABEL, 'other', NAME, 'extra'), (OLD_LABEL, 'other', NAME, NAME)):
            with self.subTest(names=names):
                port = pp.PairedPort(Mock(details={'session_alias': 'test'}), None, Mock())
                port.inventory = sorted((OLD_LABEL, 'other'))
                port.config_name = port.clone_name = NAME
                port._owned = True
                port.ns = home(*names)
                port._click = Mock()
                self.assertRaises(Blocked, port._open)
                self.assertRaises(Blocked, port._delete)
                port._click.assert_not_called()
        self.assertRaises(Blocked, pp.deletion_confirmation, dialog(), OLD_LABEL, [OLD_LABEL], menu=menu())

    def test_legacy_package_and_resource_ids_cannot_authorize_current_fixture(self):
        for key in ('text', 'content-desc'):
            ns = config()
            pp.by_id(ns, pp.H+'iv_icon').set(key, OLD_PACKAGE)
            self.assertRaises(Blocked, pp._options, ns, TOKEN)
        for package in (pp.HOST, OLD_PACKAGE):
            ns = fixture('1', package=package)
            for n in ns:
                n.set('resource-id', n.get('resource-id').replace(pp.P, OLD_PACKAGE+':id/'))
            self.assertRaises(Blocked, pp._probe, ns)
        port = pp.PairedPort(Mock(details={'session_alias': 'test'}), None, Mock())
        self.assertRaises(Blocked, pp.Port._activate, port, OLD_PACKAGE)
        port.phone.action.assert_not_called()

    def test_picker_cannot_dispatch_even_if_lookup_returns_legacy_button(self):
        def row(label):
            return node('', '', node(pp.NAME, label), node(pp.H+'iv_icon'),
                        node(pp.H+'iv_btn', role='Button'))

        old = row(OLD_LABEL)
        button = pp.by_id(list(old.iter()), pp.H+'iv_btn')
        port = pp.PairedPort(Mock(details={'session_alias': 'test'}), None, Mock())
        port.before_install = (OLD_LABEL,)
        port.ns = screen(node('', '选择应用程序'), node('', '', old, row(pp.LABEL), role='RecyclerView'))
        port._return, port._add, port._click = Mock(), Mock(), Mock()
        with patch.object(pp.picker_scan, 'scan', return_value=(OLD_LABEL, pp.LABEL)), \
                patch.object(pp.picker_scan, 'choose', return_value=button) as choose:
            self.assertRaisesRegex(Blocked, '候选行不符', port._select)
        choose.assert_called_once()
        port._click.assert_not_called()
        port.phone.action.assert_not_called()

    def test_conflicting_identity_vetoes_the_card_task_and_delete_menu(self):
        for attr in ('content-desc', 'text', 'hint', 'tooltip-text', 'state-description'):
            for other in (OLD_LABEL, OLD_PACKAGE, 'existing', '打开 existing'):
                with self.subTest(attr=attr, other=other):
                    prior = [OLD_LABEL, 'existing']
                    cards = home(*prior, NAME)
                    pp._logo(pp._row(cards, NAME)).set(attr, other)
                    self.assertRaises(Blocked, pp._row, cards, NAME)
                    running = screen(card(NAME, True))
                    running[0].set(attr, other)
                    self.assertRaises(Blocked, pp._row, running, NAME, prior)
                    items = menu()
                    pp.by_id(items, pp.H+'iv_logo').set(attr, other)
                    self.assertRaises(Blocked, pp._delete_menu, items, NAME, prior)
                    self.assertRaises(Blocked, pp.deletion_confirmation,
                                      dialog(), NAME, prior, menu=items)

    def test_warning_on_a_different_target_prevents_final_confirmation(self):
        for attr in ('hint', 'tooltip-text', 'state-description'):
            warning = dialog()
            pp.by_id(warning, pp.H+'tv_btn_del').set(attr, '删除 ' + OLD_LABEL)
            self.assertRaises(Blocked, pp.deletion_confirmation,
                              warning, NAME, [OLD_LABEL], menu=menu())

    def test_unlabelled_extra_card_cannot_disappear_from_inventory(self):
        ns = home(OLD_LABEL)
        ns.extend(screen(node(pp.H+'ll_main', '', node(pp.H+'iv_logo'))))
        self.assertRaises(Blocked, pp.home, ns)

    def test_lost_reply(self):
        port, cases = self.execute(lost=True)
        self.assertEqual(cases[3]['status'], 'blocked')
        self.assertEqual(port.events.count('create'), 1)
        self.assertNotIn('open_clone', port.events)
        self.assertIsNone(cases[-1]['first'])
        self.assertTrue(port.dirty)
        self.assertNotIn('long_press', port.events)

    def test_old_marker_is_failure_without_clear(self):
        port, cases = self.execute(stale=True)
        self.assertEqual(cases[5]['status'], 'failed')
        self.assertIn('旧数据', cases[5]['reason'])
        self.assertNotIn(pp.P + 'input', port.events)
        self.assertNotIn('clear_marker', port.events)
        self.assertNotIn('long_press', port.events)
        self.assertNotIn('confirm_delete', port.events)
        self.assertTrue(port.dirty)

    def test_wrong_confirmation_blocks(self):
        port, cases = self.execute(changed=True)
        self.assertTrue(port.dirty)
        self.assertNotIn('confirm_delete', port.events)
        self.assertEqual(cases[-1]['status'], 'blocked')

    def test_ambiguous_inventory(self):
        with self.assertRaises(Blocked):
            pp.home(home('other', 'OTHER'))
        ns = home('other')
        ns[-1].set('scrollable', 'true')
        with self.assertRaises(Blocked):
            pp.home(ns)

    def test_options_reject_another_package_or_multiple_names(self):
        for extra in (node('', 'org.other.application'), node(pp.NAME, NAME)):
            with self.assertRaises(Blocked):
                pp._options(screen(node(pp.NAME, NAME), extra,
                                   node('', '克隆', role='Button')), TOKEN)

    def test_preexisting_or_missing_task_cannot_be_stopped(self):
        port = pp.PairedPort(Mock(details={'session_alias': 'a'}), None, Mock())
        port.initial_tasks = ['other']
        port.inventory = ['other']
        port.clone_name = NAME
        port.ns = screen(card(NAME))
        with self.assertRaises(Blocked):
            port._delta_task([NAME])
        port.initial_tasks = [NAME]
        with self.assertRaises(Blocked):
            port._delta_task([NAME])

    def test_nested_card_binding(self):
        ns = screen(card(NAME, True), card('other', True))
        row = pp._row(ns, NAME)
        button = pp._stop(row)
        expression = pp.controls.row_witness(ns, button, row, pp.NAME)
        self.assertIn('ancestor::*[1]', expression)
        self.assertIn('ll_main', expression)
        self.assertIn(NAME, expression)
        for wrong in (pp._row(ns, 'other'), card(NAME, True)):
            self.assertRaises(Blocked, pp.controls.row_witness, ns, button, wrong, pp.NAME)
        button.set('text', '全部停止')
        self.assertRaises(Blocked, pp._stop, row)

    def test_empty_requires_consistency(self):
        tip = node(pp.H+'tv_empty_tip', '没有运行克隆的应用程序')
        ns = screen(node('', '任务管理'), tip)
        self.assertEqual(pp.tasks(ns), [])
        self.assertRaises(Blocked, pp.tasks, ns+screen(card(NAME, True)))
        tip.set('text', '加载中')
        self.assertRaises(Blocked, pp.tasks, ns)

    def test_exact_single_menu_and_warning(self):
        self.assertRaises(Blocked, pp.deletion_confirmation, dialog(), NAME, [])
        for bad in (menu()+[node('', '批量删除')], menu()+menu(), []):
            self.assertRaises(Blocked, pp.deletion_confirmation, dialog(), NAME, [], menu=bad)
        self.assertRaises(Blocked, pp.deletion_confirmation, dialog(), NAME, [NAME], menu=menu())
        self.assertRaises(Blocked, pp.deletion_confirmation, dialog(True), NAME, [], menu=menu())

    def test_default_name_and_controls(self):
        ns = config()
        for rid, attr, value in [('et_name','text','other'), ('tv_btn_ok','text','删除'),
                                 ('tv_btn_ok','enabled','false')]:
            ns = config()
            pp.by_id(ns, pp.H+rid).set(attr, value)
            self.assertRaises(Blocked, pp._options, ns, TOKEN)

    def test_clear_control_must_share_root(self):
        ns = fixture('1', TOKEN)
        clear = pp.by_id(ns, pp.P+'clear_marker')
        ns[0].remove(clear)
        self.assertRaises(Blocked, pp._probe, ns)

    def test_verify_action_chain(self):
        keys = ('preselect', 'selected', 'options', 'created', 'opened', 'saved', 'running', 'stopped', 'reopened',
                'clear_input', 'cleared', 'delete_row', 'delete_menu', 'delete_dialog', 'removed')
        points = {key: {'name': f'frame-{i:05d}'} for i,key in enumerate(keys, 1)}
        times = {v['name']: {'at': f'2026-01-01T00:00:{i:02d}Z'}
                 for i,v in enumerate(points.values(), 1)}
        actions = []
        for action, i in zip(('select','create','open_clone','marker','tap','stop','open_clone',
                              'marker','clear_marker','long_press','delete','confirm_delete'),
                              (1,3,4,5,5,7,8,9,10,12,13,14)):
            at = f'2026-01-01T00:00:{i:02d}.500Z'
            actions.append(dict(action=action, acknowledged=True, sent_at=at, ended_at=at))
        pair_verify._action_chain(actions, points, times)
        for bad in ([actions[:i]+actions[i+1:] for i in range(len(actions))]
                    + [actions+[actions[-1]], actions+[dict(actions[-1], action='unknown')],
                       actions[:10]+[dict(actions[9], action='back')]+actions[10:]]):
            with self.assertRaises((ValueError, RuntimeError)):
                pair_verify._action_chain(bad, points, times)
        points['delete_menu'] = points['delete_dialog']
        with self.assertRaises((ValueError, RuntimeError)):
            pair_verify._action_chain(actions, points, times)

    def saved_port(self, fronts, sources):
        self.enterContext(patch.dict(os.environ, AT01_ADB='/test/adb', ANDROID_HOME='', ANDROID_SDK_ROOT=''))
        phone = Mock(details={'session_alias': 'synthetic'}, serial='synthetic')
        phone.front.side_effect = fronts
        phone.source.side_effect = sources
        port = pp.PairedPort(phone, None, Mock())
        port.view = SimpleNamespace(front=pp.HOST, xml='saved')
        port.op, port._saved, port._owned = 'back', True, True
        port.proof = dict(name='sample', xml='a'*64, png='b'*64)
        port._sample = Mock()
        return port

    def test_transient_foreground_timeout_rechecks_before_single_back(self):
        h = pp.HOST
        error = diagnostic()
        for fronts, sources in (([error,h,h], ['saved']), ([h,error,h,h], ['saved','saved'])):
            with self.subTest(count=len(fronts)):
                port = self.saved_port(fronts, sources)
                port._return()
                port.fixture.check.assert_called_once()
                self.assertEqual(port.phone.source.call_count, len(sources))
                self.assertEqual(port.phone.front.call_count, len(fronts))
                port.phone.action.assert_called_once_with('back', '/back', {})
                port._sample.assert_called_once()
                self.assertEqual(port.witnesses, dict(return_recheck=port.proof))

    def test_foreground_wire_format(self):
        # Exercise the actual HTTP decoding, 420-character limit, guard
        # and command ordering. Only the loopback connection is mocked.
        from workbench.blind import device
        import json

        def response(status, value):
            reply = Mock(status=status)
            reply.read.return_value = json.dumps({'value':value}).encode()
            return reply

        prefix = '500 unknown error: '
        with TemporaryDirectory(prefix='synthetic') as tmp:
            base = Path(tmp).resolve()
            adb = base/'host'/'adb'
            sdk = base/'sdk'
            sdk_adb = sdk/'platform-tools'/'adb'
            adb.parent.mkdir()
            sdk_adb.parent.mkdir(parents=True)
            adb.write_bytes(b'fake')
            sdk_adb.write_bytes(b'separate fixture')
            # Insert the literal path last. A temporary parent may itself
            # contain the synthetic serial placeholder.
            detail = TIMEOUT[len(prefix):].replace('synthetic', r'demo\:1234').replace(
                '/test/adb', str(sdk_adb))
            for status, kind, text, accept in (
                    (500, 'unknown error', detail, True),
                    (500, 'unknown error', detail.replace(r'-s demo\:1234 ', r'-s demo\:1235 '), False),
                    (500, 'unknown error', detail.replace(r'\:', r'\\:'), False),
                    (500, 'unknown error', detail + ' ', False),
                    (500, 'invalid session id', detail, False),
                    # The rendered string is identical but the error field is not.
                    (500, 'unknown error: '+detail.split(': ', 1)[0], detail.split(': ', 1)[1], False),
                    (404, 'unknown error', detail, False)):
                with self.subTest(status=status, kind=kind, accept=accept), patch.dict(
                        os.environ, AT01_ADB=str(adb), ANDROID_HOME=str(sdk),
                        ANDROID_SDK_ROOT=str(sdk)), patch.object(device.http.client, 'HTTPConnection') as http:
                    phone = device.Phone(base)
                    phone.details = dict(session_alias='synthetic')
                    phone.route, phone.serial = '/session/example', 'demo:1234'
                    port = pp.PairedPort(phone, None, Mock())
                    port.view = SimpleNamespace(front=pp.HOST, xml='<hierarchy/>')
                    port.op, port._saved, port._owned = 'back', True, True
                    port.proof = dict(name='sample', xml='a'*64, png='b'*64)
                    port._sample = Mock()
                    conn = http.return_value
                    conn.getresponse.side_effect = [
                        response(status, dict(error=kind, message=text)),
                        response(200, pp.HOST), response(200, port.view.xml),
                        response(200, pp.HOST), response(200, None)]
                    expected = [('GET', '/appium/device/current_package')]
                    if accept:
                        port._return()
                        port.fixture.check.assert_called_once()
                        expected += [expected[0], ('GET', '/source'), expected[0], ('POST', '/back')]
                    else:
                        with self.assertRaises(pp.RemoteError):
                            port._return()
                        port.fixture.check.assert_not_called()
                    actual = [(c.args[0], c.args[1]) for c in conn.request.call_args_list]
                    self.assertEqual(actual, [(method, phone.route+suffix) for method, suffix in expected])

    def test_sdk_and_host_paths_cannot_substitute_each_other(self):
        sdk = '/sdk'
        driver = TIMEOUT.replace('/test/adb', '/sdk/platform-tools/adb')
        for home, root, detail, expected in (
                (sdk, sdk, driver, True), (sdk, sdk, TIMEOUT, False),
                (sdk, '/other', driver, False), ('', sdk, driver, False),
                (sdk, '', TIMEOUT, False), ('relative', 'relative', TIMEOUT, False),
                ('', '', TIMEOUT, True), ('', '', driver, False)):
            with self.subTest(home=home, root=root, expected=expected), patch.dict(
                    os.environ, AT01_ADB='/test/adb', ANDROID_HOME=home, ANDROID_SDK_ROOT=root):
                self.assertEqual(pp._foreground_timeout(diagnostic(detail), 'synthetic'), expected)

    def test_timeout_like_diagnostics_do_not_authorize_recheck(self):
        for text in ('500 invalid session id: session timeout', '500 no such driver: timeout',
                     '500 unknown error: timeout was not reached',
                     '500 unknown error: socket hang up, increase adbExecTimeout or timeout',
                     '500 unknown error: window query timed out after 20000ms',
                     TIMEOUT.replace('synthetic', 'other'), TIMEOUT.replace('5037', '5038'),
                     TIMEOUT.replace('displays', 'windows'), TIMEOUT.replace('/test/adb', '/other/adb'),
                     TIMEOUT.replace('20000ms', '1000ms'), TIMEOUT[:-1], TIMEOUT + ' cancelled'):
            with self.subTest(text=text):
                port = self.saved_port([diagnostic(text), pp.HOST, pp.HOST], ['saved'])
                with self.assertRaises(pp.RemoteError):
                    port._return()
                self.assertEqual(port.phone.front.call_count, 1)
                port.phone.action.assert_not_called()
                self.assertFalse(port.witnesses)
        self.assertFalse(pp._foreground_timeout(pp.RemoteError(TIMEOUT), 'synthetic'))
        # Even a perfect-looking 420-character prefix can hide more detail.
        prefix = '500 unknown error: '
        path = '/' + 'x' * (420 - len(TIMEOUT) + len(prefix) + 4) + '/adb'
        clipped = TIMEOUT.replace('/test/adb', path)
        self.assertEqual(len(clipped) - len(prefix), 420)
        with patch.dict(os.environ, AT01_ADB=path, ANDROID_HOME='', ANDROID_SDK_ROOT=''):
            self.assertFalse(pp._foreground_timeout(diagnostic(clipped), 'synthetic'))

    def test_recheck_never_retries_actions_or_reuses_stale_xml(self):
        h = pp.HOST
        error = diagnostic()
        for fronts, sources, failure in (
                ([h,error,h,h], ['saved','different'], Blocked),
                ([error,'other'], [], Blocked),
                ([error,h,'other'], ['saved'], Blocked),
                ([h,error,error], ['saved'], Blocked),
                ([error,h,error], ['saved'], Blocked),
                ([h], [error], pp.RemoteError),
                ([pp.RemoteError('404 invalid session id: timeout')], [], pp.RemoteError),
                ([pp.RemoteError('500 unclassified')], [], pp.RemoteError),
                ([TimeoutError()], [], TimeoutError)):
            with self.subTest(calls=len(fronts), failure=failure):
                port = self.saved_port(fronts, sources)
                with self.assertRaises(failure):
                    port._return()
                port.phone.action.assert_not_called()
                port._sample.assert_not_called()
                self.assertNotIn('private-detail', str(port.witnesses))
        for stop in ('guard', 'fixture', 'cleanup'):
            port = self.saved_port([error,h,h], ['saved'])
            if stop == 'guard':
                port.phone.guard.side_effect = Blocked('stop')
            elif stop == 'fixture':
                port.fixture.check.side_effect = Blocked('lost')
            else:
                port.op = 'cleanup'
            with self.assertRaises((Blocked, pp.RemoteError)):
                port._return()
            self.assertEqual(port.phone.front.call_count, 1)
            port.phone.action.assert_not_called()
        for branch in ('action', 'sample'):
            port = self.saved_port([h,h], ['saved'])
            (port.phone.action if branch == 'action' else port._sample).side_effect = error
            with self.assertRaises(pp.RemoteError):
                port._return()
            port.phone.action.assert_called_once()
            self.assertEqual(port.witnesses, {})

    def test_race_after_lookup(self):
        port = pp.PairedPort(Mock(details={'session_alias': 'a'}), None, Mock())
        port.view = SimpleNamespace(front=pp.HOST, xml='before')
        port.phone.front.return_value = pp.HOST
        port.phone.source.return_value = 'after'
        port.phone.cmd.return_value = [{pp.W3C: 'element'}]
        port.ns = [node(pp.H + 'tv_btn_ok', '确定', role='Button')]
        with self.assertRaises(Blocked):
            port._click(port.ns[0], 'confirm_delete')
        port.phone.action.assert_not_called()
