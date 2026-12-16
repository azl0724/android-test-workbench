"""Synthetic adapter tests. No device, fixture installation, or historical results."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET

from workbench.clone import paired_port as pp
from workbench.clone.lifecycle import Blocked, run

TOKEN = 'ATW' + 'a' * 16
NAME = pp.LABEL + '(1)'


def node(key='', text='', *children, role='TextView', enabled=True, package=pp.HOST):
    n = ET.Element('node', {'package': package, 'class': 'android.widget.' + role,
                   'text': text, 'resource-id': key, 'enabled': str(enabled).lower(),
                   'clickable': 'true' if role == 'Button' else 'false'})
    n.extend(children)
    return n


def screen(*children):
    return [item for n in children for item in n.iter()]


def card(name):
    return node('', '', node(pp.NAME, name), node(pp.H + 'iv_stop', role='Button'),
                role='LinearLayout')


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

    def __init__(self, folder, *, stale=False, changed=False, lost=False):
        phone = Mock(folder=folder, details={'session_alias': 'test'})
        super().__init__(phone, None, Mock())
        phone.front.side_effect = lambda: self.view.front
        self.events = []
        self.marker = 'ATW' + 'b' * 16 if stale else 'EMPTY'
        self.changed, self.lost = changed, lost
        self.frames = 0
        self.page = home('other')

    def _sample(self, package=pp.HOST):
        self.view = SimpleNamespace(front=package)
        self.ns = self.page
        self.frames += 1
        self.proof = dict(name=str(self.frames), xml='0' * 64, png='1' * 64)
        return self.ns

    def _activate(self, package):
        self.page = (fixture('1', package=pp.PROBE) if package == pp.PROBE
                     else home('other', NAME) if self._owned else home('other'))
        return self._sample(package)

    def _return(self):
        self.page = home('other', NAME) if self._owned else home('other')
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
            self.page = screen(node('', '任务管理'), card(NAME) if self._owned else node('', '暂无任务'))
        else:
            raise AssertionError(key)
        self._sample()

    def _click(self, n, action, row=None, long=False):
        self.events.append(action)
        if action == 'select':
            self.page = screen(node(pp.NAME, NAME), node('', '克隆', role='Button'))
        elif action == 'create':
            self.dirty = True
            self.page = home('other', NAME)
            if self.lost:
                raise TimeoutError()
        elif action == 'open_clone':
            self.page = fixture('3' if self._saved else '2', self.marker)
        elif action == 'stop':
            self.page = screen(node('', '任务管理'), node('', '暂无任务'))
        elif action == 'clear_marker':
            self.page = fixture('3', status='CLEARED')
        elif action == 'long_press':
            self.page = screen(node(pp.H+'tv_btn_ok', '确定', role='Button'),
                               node(pp.H+'tv_btn_no', '取消', role='Button'),
                               node('', '确定删除分身“other”吗？' if self.changed else '确定删除该分身吗？'))
        elif action == 'confirm_delete':
            self.page = home('other')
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
