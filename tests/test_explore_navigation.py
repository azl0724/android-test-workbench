"""T002 navigation checks. Synthetic XML and a local transport stub only."""
import base64
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench.blind.device import Phone, W3C
from workbench.blind.engine import Engine, UnknownAction, blank, feature_rows, seal
from workbench.blind.screen import interpret, navigation_view


PKG = 'org.example.reader'


def node(text='', extra='', body=''):
    return f'<node package="{PKG}" text="{text}" enabled="true" {extra}>{body}</node>'


def button(text, extra=''):
    return node(text, 'clickable="true" class="Button" ' + extra)


def view(body):
    return navigation_view('<hierarchy>' + body + '</hierarchy>', PKG, PKG)


class ScreenPolicy(unittest.TestCase):
    def test_countdown_changes_only_the_raw_observation(self):
        def page(n):
            return node(f'倒计时 {n} 秒', 'resource-id="title"') + button('菜单')
        a, b = page(9), page(8)
        self.assertEqual((view(a).page, view(a).state), (view(b).page, view(b).state))
        old = [interpret('<hierarchy>' + x + '</hierarchy>', PKG, PKG) for x in (a, b)]
        self.assertNotEqual(old[0].state, old[1].state)
        self.assertEqual(view(a).choices, old[0].choices)
        raw = view(button('剩余 9 秒')).choices[0]
        self.assertEqual(raw['selector']['attrs']['text'], '剩余 9 秒')
        self.assertEqual(view(node('remaining 3 seconds')).state, view(node('remaining 4 seconds')).state)

    def test_nonvolatile_changes_keep_their_identity(self):
        for a, b in [(node('1234567890'), node('2234567890')),
                     (node('会议 12:00'), node('会议 13:00')),
                     (node('版本 8'), node('版本 9')),
                     (button('菜单'), button('菜单', 'selected="true"')),
                     (node('甲') + node(), node() + node('甲')),
                     (node('甲') + node('乙'), node('甲', body=node('乙')))]:
            with self.subTest(a=a):
                self.assertNotEqual(view(a).state, view(b).state)

    def test_ancestor_and_sibling_scope(self):
        for attrs in ('resource-id="org.example:id/accountAction"', 'content-desc="支付"',
                      'resource-id="org.example:id/send_message"', 'content-desc="登录"',
                      'long-clickable="true"'):
            with self.subTest(attrs=attrs):
                group = node('', attrs, button('帮助') + node('', 'scrollable="true" class="ListView"'))
                blocked, scroll, safe = view(group + button('关于')).choices
                self.assertTrue(blocked['reason'])
                self.assertTrue(scroll['reason'])
                self.assertFalse(safe['reason'])
        self.assertTrue(view(button('my account')).choices[0]['reason'])
        danger = node('', 'clickable="true"', node('发送') + button('菜单'))
        self.assertTrue(all(e['reason'] for e in view(danger).choices))
        safe_list = node('', 'scrollable="true" class="ListView"', button('删除') + button('帮助'))
        scroll, denied, safe = view(safe_list).choices
        self.assertTrue(denied['reason'])
        self.assertFalse(scroll['reason'] or safe['reason'])

    def test_live_recheck_uses_same_policy(self):
        with tempfile.TemporaryDirectory() as temp:
            phone = Phone(temp, interpreter=navigation_view)
            phone.package = PKG
            original = '<hierarchy>' + node('倒计时 9 秒') + button('帮助') + '</hierarchy>'
            changed = original.replace('9 秒', '8 秒')
            png = base64.b64encode(b'\x89PNG\r\n\x1a\nfixtureIEND').decode()
            with patch.object(phone, 'front', return_value=PKG), \
                    patch.object(phone, 'source', return_value=original) as source, \
                    patch.object(phone, 'cmd', return_value=png) as command, \
                    patch.object(phone, 'action') as action, patch('workbench.blind.device.time.sleep'):
                observed, *_ = phone.observe()
                self.assertEqual(observed, navigation_view(original, PKG, PKG))
                command.return_value = [{W3C: 'item'}]
                source.return_value = changed
                phone.operate(observed.choices[0], observed)
                source.return_value = changed.replace('class="Button"', 'class="Button" checkable="true"')
                with self.assertRaises(RuntimeError):
                    phone.operate(observed.choices[0], observed)
                action.assert_called_once()


class Trace:
    def __init__(self, lost=None):
        self.current = 'home'
        self.log = []
        self.lost = lost

    def observe(self, launching=False):
        body = node(self.current) + {
            'home': button('菜单') + button('关于'),
            'menu': node('', 'class="ListView" scrollable="true"'),
            'more': button('帮助'),
        }.get(self.current, '')
        return view(body), body.encode(), b'fixture', PKG

    def operate(self, item, source):
        label = item if isinstance(item, str) else item['label']
        self.log.append(label)
        self.current = {'launch': 'home', '菜单': 'menu', '向下滚动': 'more',
                        '关于': 'about', '帮助': 'help', 'back': 'home'}[label]
        if label == self.lost:
            raise TimeoutError()


class Navigation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path, self.run_data = Path(temp.name), blank()

    def engine(self, trace):
        return Engine(self.path, self.run_data, trace, lambda: None)

    def test_restore_from_scroll_and_frozen_replay(self):
        first = Trace()
        # At depth two the viewport itself has changed, no tap has opened another page.
        engine = self.engine(first)
        engine.limits = dict(engine.limits, max_depth=2)
        engine.discover()
        self.assertEqual(first.log, ['launch', '菜单', '向下滚动', 'launch', '关于'])
        rows = feature_rows(self.run_data)
        self.assertEqual([r['entry']['label'] for r in rows], ['菜单', '关于', '帮助'])
        self.assertEqual(rows[-1]['reason'], '深度达到上限')
        plan = seal(self.path, self.run_data, dict(package=PKG))
        second = Trace()
        self.engine(second).replay(plan)
        self.assertEqual(second.log, ['launch', '菜单', 'launch', '关于'])
        self.assertTrue(all(r['replay']['status'] == 'passed' for r in rows[:2]))
        self.assertNotIn('replay', rows[-1])

    def test_empty_timeout_stops_discovery_even_when_page_changed(self):
        trace = Trace(lost='菜单')
        with self.assertRaises(UnknownAction):
            self.engine(trace).discover()
        self.assertEqual(trace.log, ['launch', '菜单'])
        row, pending = feature_rows(self.run_data)
        self.assertEqual(row['status'], 'blocked')
        self.assertNotEqual(row['to'], row['from'])
        self.assertEqual(len(row['proof']), 2)
        self.assertIn('停止派发', pending['reason'])

    def test_empty_timeout_stops_all_later_replay(self):
        self.engine(Trace()).discover()
        plan = seal(self.path, self.run_data, dict(package=PKG))
        trace = Trace(lost='菜单')
        with self.assertRaises(UnknownAction):
            self.engine(trace).replay(plan)
        result = feature_rows(self.run_data)[0]['replay']
        self.assertEqual(result['actual'], result['expected'])
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(trace.log, ['launch', '菜单'])

    def test_modified_case_rejected_before_launch(self):
        self.engine(Trace()).discover()
        plan = seal(self.path, self.run_data, dict(package=PKG))
        plan['cases'][0]['target'] = 'altered'
        trace = Trace()
        with self.assertRaises(RuntimeError):
            self.engine(trace).replay(plan)
        self.assertEqual(trace.log, [])


class CaptureScope(unittest.TestCase):
    def test_unattributed_children_and_time_selection(self):
        group = node('', 'clickable="true" text2="Help"', '<node text="删除"/>')
        self.assertTrue(view(group.replace('text=""', 'text="Help"')).choices[0]['reason'])
        self.assertNotEqual(view(button('09:00')).state, view(button('10:00')).state)

    def test_first_observation_follows_launch_and_stops_on_package_change(self):
        from workbench.blind.device import OutsideTarget
        with tempfile.TemporaryDirectory() as temp:
            phone = Phone(temp, interpreter=navigation_view)
            phone.package = PKG
            run = blank()
            folder = Path(temp)
            with (patch.object(phone, 'front', return_value='org.other'),
                  patch.object(phone, 'source', wraps=phone.source) as source, patch.object(phone, 'cmd') as cmd,
                  patch.object(phone, 'start') as launch, patch('workbench.blind.device.time.sleep')):
                with self.assertRaises(OutsideTarget):
                    Engine(folder, run, phone, lambda: None).discover()
                launch.assert_called_once()
                source.assert_called_once()
                cmd.assert_not_called()
                self.assertIsNone(run['events'][0]['before'])
                self.assertFalse(run['frames'])
                self.assertFalse(list(folder.glob('*.xml')) or list(folder.glob('*.png')))

    def test_drop_mixed_xml_and_late_foreground_change(self):
        from workbench.blind.device import OutsideTarget
        for mixed in (True, False):
            with self.subTest(mixed=mixed), tempfile.TemporaryDirectory() as temp:
                phone = Phone(temp, interpreter=navigation_view)
                phone.package = PKG
                calls = []
                def remote(method, suffix):
                    calls.append(suffix)
                    if suffix.endswith('/current_package'):
                        return 'org.other' if '/screenshot' in calls else PKG
                    if suffix == '/source':
                        extra = '<node package="org.other" text="private"/>' if mixed else ''
                        return '<hierarchy>' + button('Help') + extra + '</hierarchy>'
                    if suffix == '/screenshot':
                        return base64.b64encode(b'private')
                    self.fail(suffix)
                with patch.object(phone, 'cmd', side_effect=remote), patch('workbench.blind.device.time.sleep'):
                    with self.assertRaises(OutsideTarget):
                        phone.observe()
                    self.assertEqual('/screenshot' in calls, not mixed)
                    self.assertFalse(list(Path(temp).iterdir()))

    def test_unknown_session_creation_does_not_clear_marker(self):
        from workbench.blind import device
        target = dict(package=PKG, activity=PKG+'/.Start')
        with tempfile.TemporaryDirectory() as temp:
            phone = Phone(temp, interpreter=navigation_view)
            with patch.object(device, 'identify', return_value=('test', target)), \
                    patch.object(device, 'rpc', side_effect=[{'ready': True}, device.RemoteError('500')]):
                with self.assertRaises(device.RemoteError):
                    phone.connect(target)
            self.assertEqual(device.release(temp), 'unknown')
