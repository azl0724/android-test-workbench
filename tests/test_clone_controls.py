"""Offline W3C spy. No Android transport or session is started."""
from types import SimpleNamespace
from unittest import TestCase
import xml.etree.ElementTree as ET

from workbench.blind.device import W3C
from workbench.clone.controls import act, HOST, PROBE, FIXTURE
from workbench.clone.lifecycle import Blocked

TOKEN = 'ATW' + '3' * 16


def element(rid, text='', *, pkg=HOST, cls='Button', **attrs):
    return ET.Element('node', {'package': pkg, 'class': 'android.widget.' + cls,
                               'resource-id': rid, 'text': text,
                               'enabled': 'true', 'clickable': 'true', **attrs})


def screen(*children):
    root = ET.Element('hierarchy')
    row = element('row', cls='LinearLayout', clickable='false')
    root.append(row)
    row.extend(children)
    return ET.tostring(root, encoding='unicode')


class Phone:
    package = HOST

    def __init__(self, xml):
        self.view = SimpleNamespace(xml=xml, front=HOST, barrier='')
        self.fresh = xml
        self.fronts = [HOST, HOST]
        self.matches = [{W3C: 'e/1'}]
        self.actions, self.queries = [], []

    def front(self):
        return self.fronts.pop(0)

    def source(self):
        return self.fresh

    def cmd(self, method, path, payload):
        self.queries.append((method, path, payload))
        return self.matches

    def action(self, kind, path, data):
        self.actions.append((kind, path, data))


def dispatch(phone, node, **kwargs):
    kwargs.setdefault('scope', lambda xml: True)
    kwargs.setdefault('token', TOKEN)
    act(phone, phone.view, node, **kwargs)


class ControlTests(TestCase):
    def refused(self, phone, node, **kwargs):
        with self.assertRaises(Blocked):
            dispatch(phone, node, **kwargs)
        self.assertEqual(phone.actions, [])

    def test_single_click_checks_scope_twice(self):
        node = element('btn_add', '添加克隆')
        phone = Phone(screen(node))
        observed = []
        dispatch(phone, node, scope=lambda xml: observed.append(xml) is None)
        self.assertEqual(observed, [phone.view.xml, phone.fresh])
        self.assertEqual(phone.actions, [('tap', '/element/e%2F1/click', {})])
        self.assertEqual(len(phone.queries), 1)
        self.assertIn("@resource-id='btn_add'", phone.queries[0][2]['value'])

    def test_foreground_and_scopes(self):
        node = element('btn_add', '添加克隆')
        for side in (0, 1):
            phone = Phone(screen(node))
            phone.fronts[side] = PROBE
            self.refused(phone, node)
        for scope in (None, lambda xml: 1, lambda xml: False):
            self.refused(Phone(screen(node)), node, scope=scope)
        answers = iter([True, False])
        self.refused(Phone(screen(node)), node, scope=lambda xml: next(answers))
        phone = Phone(screen(node))
        phone.view.barrier = '登录、验证码或授权界面'
        self.refused(phone, node)

    def test_unique_same_context_or_no_action(self):
        node = element('btn_add', '添加克隆')
        for matches in ([], [{}], [{W3C: 'a'}, {W3C: 'b'}]):
            phone = Phone(screen(node))
            phone.matches = matches
            self.refused(phone, node)
        self.refused(Phone(screen(node, node)), node)
        for fresh in (screen(element('other', '添加克隆')),
                      screen(element('btn_add', '发送')),
                      screen(node, element('more')),
                      screen(node).replace('row', 'diff')):
            phone = Phone(screen(node))
            phone.fresh = fresh
            self.refused(phone, node)

    def test_sensitive_and_hidden_controls(self):
        for node in (element('btnPay'), element('btn_send'), element('profile', '账号'),
                     element('btn_add', '同意授权'), element('btn_add', '登录'),
                     element('btn_add', '安装'), element('btn_add', password='true'),
                     element('btn_add', enabled='false'), element('btn_add', displayed='false'),
                     element('btn_add', pkg='other.package'), element('')):
            self.refused(Phone(screen(node)), node)
        node = element('btn_add')
        self.refused(Phone(screen(node).replace('row', 'account')), node)
        self.refused(Phone(screen(node, element('ok', pkg='com.android.permissioncontroller'))), node)

    def test_destruction_requires_scoped_owner(self):
        marker = element('clone_name', TOKEN, cls='TextView', clickable='false')
        for label in ('启动', '删除', '停止', '删除分身', '删除克隆', '停止分身', '停止运行'):
            node = element('control', label)
            phone = Phone(screen(marker, node))
            dispatch(phone, node)
            self.assertEqual(len(phone.actions), 1)
            self.assertIn(TOKEN, phone.queries[0][2]['value'])
            self.refused(Phone(screen(node)), node)
            self.refused(Phone(screen(element('other', 'A'), marker, node)), node)
            self.refused(Phone(screen(marker, node)), node, token=None)
            self.refused(Phone(screen(marker, marker, node)), node)
            phone = Phone(screen(marker, node))
            phone.fresh = screen(element('clone_name', 'other'), node)
            self.refused(phone, node)
        for label in ('删除全部', '停止全部', '全部删除', '批量删除'):
            node = element('control', label)
            self.refused(Phone(screen(marker, node)), node)

    def test_confirmation_requires_exact_scoped_sentence_in_xpath(self):
        node = element('positive', '确认删除')
        for text in (f'确定删除分身“{TOKEN}”？', f'确认删除分身 {TOKEN}？', f'删除分身 {TOKEN}？'):
            prompt = element('message', text, cls='TextView', clickable='false')
            phone = Phone(screen(prompt, node, element('negative', '取消')))
            dispatch(phone, node)
            self.assertEqual(len(phone.actions), 1)
            query = phone.queries[0][2]['value']
            self.assertIn(f"@text='{text}'", query)
            self.assertNotIn('contains(', query)
            self.refused(Phone(screen(prompt, element('other', 'A'), node)), node)
            container = element('unrelated', cls='LinearLayout')
            container.append(node)
            self.refused(Phone(screen(prompt, container)), node)
            for invalid in (TOKEN, ' ' + text, text + ' ', text + '以及其他分身',
                            text.replace(TOKEN, TOKEN + 'a'), text.replace(TOKEN, 'other')):
                self.refused(Phone(screen(element('message', invalid), node)), node)
            phone = Phone(screen(prompt, node))
            phone.fresh = screen(element('message', text.replace(TOKEN, 'other')), node)
            self.refused(phone, node)

    def test_input_and_clear_are_exact(self):
        for kind, rid, value in (('search', 'search_app', FIXTURE), ('option', 'clone_name', TOKEN),
                                 ('marker', PROBE + ':id/input', TOKEN)):
            node = element(rid, cls='EditText')
            phone = Phone(screen(node))
            dispatch(phone, node, mode=kind, value=value)
            self.assertEqual(phone.actions, [(kind, '/element/e%2F1/value',
                                              {'text': value, 'value': list(value)})])
            self.refused(Phone(screen(node)), node, mode=kind, value='other')
            node.set('text', 'existing')
            self.refused(Phone(screen(node)), node, mode=kind, value=value)
        for current in ('', 'existing', TOKEN):
            node = element('search', current, cls='EditText')
            self.refused(Phone(screen(node)), node, mode='clear_search')
        node = element('search', FIXTURE, cls='EditText')
        phone = Phone(screen(node))
        dispatch(phone, node, mode='clear_search')
        self.assertEqual(phone.actions, [('clear_search', '/element/e%2F1/clear', {})])

    def test_fixture_never_touches_original(self):
        for package in (HOST, PROBE):
            for rid, text, kwargs in (('save', 'Save', {}),
                                      ('input', '', dict(mode='marker', value=TOKEN))):
                node = element(PROBE + ':id/' + rid, text, pkg=package,
                               cls='EditText' if rid == 'input' else 'Button')
                phone = Phone(screen(node))
                dispatch(phone, node, **kwargs)
                self.assertEqual(len(phone.actions), 1)
                original = Phone(screen(node))
                original.view.front = PROBE
                self.refused(original, node, **kwargs)
                self.refused(Phone(screen(node)), node, token=None, **kwargs)
        node = element('other', cls='EditText')
        self.refused(Phone(screen(node)), node, mode='marker', value=TOKEN)

    def test_lost_ack_is_not_retried(self):
        class Lost(Phone):
            def action(self, *args):
                super().action(*args)
                raise TimeoutError

        node = element('add', '添加克隆')
        phone = Lost(screen(node))
        with self.assertRaises(TimeoutError):
            dispatch(phone, node)
        self.assertEqual(len(phone.actions), 1)
