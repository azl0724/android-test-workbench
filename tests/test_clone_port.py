"""Synthetic UiAutomator trees and Appium responses. No installed app or hardware."""
import base64
from hashlib import sha256
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from workbench.blind.device import W3C
from workbench.blind.screen import interpret
from workbench.clone import lifecycle
from workbench.clone.port import HOST, PROBE, LABEL, Port


def identify(package):
    assert package == PROBE
    return 'synthetic', dict(app_version='1.0', version_code='1', activity=PROBE+'/.MainActivity')


PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=')


def widget(parent, rid, text='', cls='TextView', desc='', click=False, pkg=HOST, enabled=True):
    kind = 'android.widget.' + cls
    return ET.SubElement(parent, kind, {
        'package': pkg, 'class': kind, 'resource-id': pkg + ':id/' + rid, 'text': text,
        'content-desc': desc, 'enabled': str(enabled).lower(), 'displayed': 'true',
        'clickable': str(click or cls in ('Button', 'EditText')).lower(),
        'password': 'false', 'scrollable': 'false', 'checkable': 'false',
        'selected': 'false', 'checked': 'false', 'bounds': '[10,20][200,60]'})


class FakePhone:
    """Use Port(phone, phone.capture). Patch workbench.clone.port.identify with identify."""
    serial = 'synthetic'
    package = HOST
    confirm = '确定删除分身“{}”？'
    stop_label = '停止分身'
    fault = ''

    def __init__(self, folder, alias='offline'):
        self.folder = Path(folder)
        self.folder.mkdir(exist_ok=True, parents=True)
        self.details = {'session_alias': alias}
        self.screen = 'home'
        self.inventory = ['既有项']
        self.token = self.query = self.value = ''
        self.marker = 'EMPTY'
        self.pid = '1' * 32
        self.running = False
        self.opens = self.frames = 0
        self.log = []

    def front(self):
        return PROBE if self.screen == 'original' else HOST

    def source(self):
        root = ET.Element('hierarchy', rotation='0')
        body = widget(root, 'root', cls='LinearLayout', pkg=self.front())
        if self.screen == 'home':
            widget(body, 'title', 'Clone App')
            widget(body, 'iv_btn_create', cls='ImageButton', desc='添加克隆', click=True)
            for name in self.inventory:
                row = widget(body, 'item', cls='LinearLayout')
                widget(row, 'tv_name', name)
                if name == self.token:
                    widget(row, 'open', '启动', 'Button')
                    if self.running:
                        widget(row, 'stop', self.stop_label, 'Button')
                    elif self.opens and self.fault != 'no_stop':
                        widget(row, 'state', '已停止')
                    widget(row, 'remove', '删除分身', 'Button')
        elif self.screen == 'picker':
            widget(body, 'title', '选择应用')
            widget(body, 'search', self.query, 'EditText', desc='搜索应用')
            row = widget(body, 'fixture', cls='LinearLayout', click=True)
            widget(row, 'name', LABEL)
            widget(row, 'package', PROBE)
            if self.fault == 'permission':
                widget(body, 'alert', '请授予权限')
        elif self.screen == 'options':
            widget(body, 'app_name', LABEL)
            widget(body, 'option_name', self.token, 'EditText', desc='分身名称')
            widget(body, 'create', '创建分身', 'Button')
        elif self.screen in ('original', 'clone'):
            original = self.screen == 'original'
            marker = 'EMPTY' if original else self.marker
            widget(body, 'process_id', '0' * 32 if original else self.pid, pkg=PROBE)
            widget(body, 'marker', marker, pkg=PROBE)
            widget(body, 'status', 'SAVED' if self.value and marker == self.value else 'READY', pkg=PROBE)
            widget(body, 'input', '' if original else self.value, 'EditText', pkg=PROBE)
            widget(body, 'save', 'Save', 'Button', pkg=PROBE, enabled=marker == 'EMPTY')
        elif self.screen == 'dialog':
            name = '既有项' if self.fault == 'wrong_name' else self.token
            widget(body, 'message', self.confirm.format(name))
            widget(body, 'confirm', '确认删除', 'Button')
        else:
            raise AssertionError(self.screen)
        return ET.tostring(root, encoding='unicode')

    def observe(self, launching=False):
        xml, front = self.source(), self.front()
        view = interpret(xml, front, front)
        view.xml, view.front = xml, front
        return view, xml.encode(), PNG, front

    def capture(self):
        view, xml, png, _ = self.observe()
        self.frames += 1
        name = 'frame-%04d' % self.frames
        for ext, raw in (('xml', xml), ('png', png)):
            (self.folder / (name + '.' + ext)).write_bytes(raw)
        return view, dict(name=name, xml=sha256(xml).hexdigest(), png=sha256(png).hexdigest())

    def cmd(self, method, path, payload):
        assert (method, path, payload['using']) == ('POST', '/elements', 'xpath')
        # Evaluate direct predicates in the subset emitted by controls.act.
        xpath = payload['value']
        direct = re.split(r' and (?:parent::|ancestor::|\.//)', xpath)[0]
        attrs = re.findall(r"@([\w-]+)='([^']*)'", direct.replace("not(@displayed='false')", ''))
        assert attrs and '@resource-id=' in direct
        tree = ET.fromstring(self.source())
        matches = [n for n in tree.iter() if all(n.get(k) == v for k, v in attrs)]
        return [{W3C: n.get('resource-id').split('/')[-1]} for n in matches]

    def action(self, mode, path, data):
        if mode == 'activate':
            assert data['script'] == 'mobile: activateApp'
            self.screen = {HOST: 'home', PROBE: 'original'}[data['args'][0]['appId']]
            return
        if mode == 'back':
            assert self.screen == 'clone'
            self.screen = 'home'
            if self.opens == 2 and self.fault == 'drift':
                self.inventory.append('其他新增项')
            return
        _, _, rid, verb = path.split('/')
        assert self.front() == HOST
        self.log.append((rid, verb))
        if verb == 'value':
            value = data['text']
            assert list(value) == data['value']
            if rid == 'search':
                self.query = value
            elif rid == 'option_name':
                self.token = value
            else:
                assert rid == 'input' and self.screen == 'clone'
                self.value = value
        elif verb == 'clear':
            assert rid == 'search' and self.query == LABEL
            self.query = ''
        elif rid == 'iv_btn_create':
            self.screen = 'picker'
        elif rid == 'fixture':
            assert not self.query
            self.screen = 'options'
        elif rid == 'create':
            assert self.token and self.token not in self.inventory
            self.inventory.append(self.token)
            self.screen = 'home'
            if self.fault == 'lost_create':
                raise TimeoutError
        elif rid == 'open':
            self.opens += 1
            self.running = True
            self.screen = 'clone'
        elif rid == 'save':
            assert self.screen == 'clone' and self.value == self.token
            self.marker = self.value
        elif rid == 'stop':
            self.running = False
            self.value = ''
            if self.fault != 'same_pid':
                self.pid = '2' * 32
        elif rid == 'remove':
            self.screen = 'dialog'
        elif rid == 'confirm':
            assert self.screen == 'dialog'
            self.inventory.remove(self.token)
            self.screen = 'home'
        else:
            raise AssertionError(path)


class PortTests(unittest.TestCase):
    def run_phone(self, index=1, **options):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        phone = FakePhone(tmp.name, 'offline-' + str(index))
        for key, value in options.items():
            setattr(phone, key, value)
        adapter = Port(phone, phone.capture)
        token = 'ATW%016x' % (0xABC0 + index)
        with patch('workbench.clone.port.identify', identify):
            cases = lifecycle.run(adapter, token)
        return phone, adapter, cases

    def test_two_independent_sessions(self):
        tokens = set()
        for i, prompt in enumerate(('确定删除分身“{}”？', '确认删除分身 {}？'), 1):
            phone, port, cases = self.run_phone(i, confirm=prompt, stop_label='停止运行')
            self.assertEqual([c['id'] for c in cases], ['L%02d' % n for n in range(1, 12)])
            for case in cases:
                self.assertTrue(case['first'] and case['first']['passed'], (case['id'], case['reason']))
                self.assertEqual(case['first']['session'], 'offline-' + str(i))
                self.assertIsNone(case['replay'])
                for side in ('before', 'after'):
                    proof = case['first'][side]
                    for ext in ('xml', 'png'):
                        raw = (phone.folder / (proof['name'] + '.' + ext)).read_bytes()
                        self.assertEqual(sha256(raw).hexdigest(), proof[ext])
            self.assertEqual([step['op'] for step in port.trace], list(lifecycle.OPS))
            self.assertEqual(phone.inventory, ['既有项'])
            self.assertFalse(port.dirty or port.input_dirty or phone.query)
            self.assertEqual(phone.marker, phone.token)
            tokens.add(phone.token)
            self.assertEqual([key for key, _ in phone.log],
                             ['iv_btn_create', 'search', 'search', 'fixture', 'option_name',
                              'create', 'open', 'input', 'save', 'stop', 'open', 'remove', 'confirm'])
        self.assertEqual(len(tokens), 2)

    def test_no_authorization(self):
        phone, _, cases = self.run_phone(fault='permission')
        self.assertEqual(phone.log, [('iv_btn_create', 'click')])
        self.assertEqual(cases[1]['status'], 'blocked')
        self.assertIn('权限', cases[1]['reason'])

    def test_recheck_before_delete(self):
        for fault, forbidden in [('drift', 'remove'), ('wrong_name', 'confirm')]:
            with self.subTest(fault=fault):
                phone, port, cases = self.run_phone(fault=fault)
                self.assertTrue(cases[9]['first'] and cases[9]['first']['passed'], cases[9]['reason'])
                self.assertNotIn((forbidden, 'click'), phone.log)
                self.assertTrue(port.dirty)
                self.assertEqual(cases[10]['status'], 'blocked')
                self.assertIn(phone.token, phone.inventory)

    def test_restart_requires_stop_and_new_process(self):
        for fault, opens, status in [('same_pid', 2, 'failed'), ('no_stop', 1, 'blocked')]:
            with self.subTest(fault=fault):
                phone, port, cases = self.run_phone(fault=fault)
                self.assertEqual(phone.opens, opens)
                self.assertEqual(cases[9]['status'], status)
                self.assertTrue(cases[10]['first']['passed'])
                self.assertFalse(port.dirty)

    def test_lost_create_only_reconcile_and_cleanup(self):
        phone, port, cases = self.run_phone(fault='lost_create', confirm='删除分身 {}？')
        self.assertEqual(phone.log.count(('create', 'click')), 1)
        self.assertEqual(phone.opens, 0)
        self.assertTrue(cases[4]['first']['passed'])
        self.assertTrue(cases[10]['first'] and cases[10]['first']['passed'], cases[10]['reason'])
        self.assertFalse(port.dirty)
