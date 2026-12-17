"""T002 navigation checks. Synthetic XML and a local transport stub only."""
import base64
from dataclasses import asdict
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench.blind.device import Phone, W3C
from workbench.blind.engine import Engine, UnknownAction, blank, feature_rows, seal
from workbench.blind.screen import DRIFT_CATEGORIES, View, drift_categories, interpret, navigation_view


PKG = 'org.example.reader'


def node(text='', extra='', body=''):
    return f'<node package="{PKG}" text="{text}" enabled="true" {extra}>{body}</node>'


def button(text, extra=''):
    return node(text, 'clickable="true" class="Button" ' + extra)


def view(body):
    return navigation_view('<hierarchy>' + body + '</hierarchy>', PKG, PKG)


class DriftCategories(unittest.TestCase):
    def test_unchanged_normalized_state_and_geometry(self):
        a = view(button('剩余 9 秒', 'bounds="[1,2][3,4]"'))
        b = view(button('剩余 8 秒', 'bounds="[2,3][4,5]"'))
        self.assertNotEqual(a.choices, b.choices)
        self.assertEqual(drift_categories(a, b), ())
        self.assertEqual(drift_categories(view(node('甲')), view(node('甲', 'bounds="[1,2][3,4]"'))), ())

    def test_components_follow_normalized_state_inputs(self):
        for before, after, expected in (
            (node('甲') + node('乙'), node('甲', body=node('乙')), ('shape',)),
            (node('甲'), node() + node('甲'), ('shape',)),
            (node('甲', 'selected="true"') + node('乙', 'content-desc="内容"'),
             node('乙', 'content-desc="内容"', body=node('甲', 'selected="true"')), ('shape',)),
            (node('甲'), node('甲', 'checked="true"'), ('control',)),
            (node('甲') + node(), node() + node('甲'), ('text',)),
            (node('甲'), node('甲', 'content-desc="非类别"'), ('description',)),
            (node('甲', 'resource-id="title"'), node('乙', 'resource-id="title"'), ('heading', 'text')),
            (node('甲'), node('乙', 'content-desc="shape"'), ('text', 'description')),
            (button('帮助'), button('关于'), ('text', 'policy')),
            (node('', 'scrollable="true" class="ListView" index="1"'),
             node('', 'scrollable="true" class="ListView" index="2"'), ('policy',)),
            (node('甲', 'resource-id="title"') + button('帮助'),
             node('乙', 'resource-id="title" selected="true" class="TextView"')
             + button('关于', 'content-desc="注入内容"'),
             ('shape', 'heading', 'control', 'text', 'description', 'policy')),
        ):
            with self.subTest(expected=expected):
                a, b = view(before), view(after)
                self.assertNotEqual(a.state, b.state)
                self.assertEqual(drift_categories(a, b), expected)
                self.assertEqual(drift_categories(b, a), expected)

    def test_existing_view_and_serialization_contract(self):
        self.assertEqual(DRIFT_CATEGORIES,
                         ('shape', 'heading', 'control', 'text', 'description', 'policy', 'unknown'))
        live = view(button('帮助'))
        self.assertEqual((live.page, live.state),
                         ('589c7c266ef426532cdc8b52', 'daa841dbaf77f806e2a4a3f4'))
        data = asdict(live)
        self.assertEqual(set(data), {'page', 'state', 'title', 'choices', 'barrier', 'notice'})
        self.assertEqual(vars(live), data)
        self.assertEqual(live.__getstate__(), data)
        restored = View(**data)
        self.assertEqual(live, restored)
        self.assertEqual(repr(live), repr(restored))
        self.assertEqual(drift_categories(live, restored), ())
        self.assertEqual(drift_categories(restored, view(button('关于'))), ('unknown',))
        self.assertEqual(drift_categories(live, view(node('请先登录'))), ('unknown',))
        restored._drift_parts = {'injected': 'content'}
        self.assertEqual(drift_categories(restored, view(button('关于'))), ('unknown',))
        live.state = 'injected'
        self.assertEqual(drift_categories(live, view(button('关于'))), ('unknown',))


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

    def test_only_a_clipped_passive_icon_with_column_witnesses_is_ignored(self):
        def icon(top, height, **changes):
            attrs = {k: 'false' for k in ('checked', 'checkable', 'clickable', 'long-clickable',
                     'scrollable', 'focusable', 'focused', 'password', 'selected')}
            attrs.update({'class': 'android.widget.ImageView', 'displayed': 'true',
                          'bounds': f'[40,{top}][80,{top+height}]'})
            attrs.update(changes)
            return node('', ' '.join(f'{k}="{v}"' for k,v in attrs.items()))

        def screen(edge='', shift=0, references=3, label='帮助', disclosure=False):
            def row(top, bottom, prefix, text):
                return node('', f'class="Row" bounds="[10,{top}][710,{bottom}]" clickable="true"',
                            prefix + node(text, 'class="android.widget.TextView"') +
                            (icon(top+2, 20) if disclosure else ''))
            rows = row(154, 189+shift, edge, label)
            for i in range(references):
                y = 200+120*i+shift
                rows += row(y, y+108, icon(y+34, 40), str(i))
            rows += row(1152+shift, 1260+shift, icon(1186+shift, 40), '关于')
            return view(node('', 'class="ScrollView" scrollable="true" bounds="[0,154][720,1280]"', rows))

        baseline, shifted = screen(), screen(icon(154, 8), 11)
        self.assertEqual((baseline.page, baseline.state, baseline.choices),
                         (shifted.page, shifted.state, shifted.choices))
        self.assertEqual(drift_categories(baseline, shifted), ())
        self.assertNotEqual(screen(icon(154, 8), 11, 0).page, screen(references=0).page)
        self.assertNotEqual(screen(icon(154, 8), 11, label='帮助中心').state, baseline.state)
        for edge in (icon(154, 11), icon(155, 8), icon(154, 8, selected='true'),
                     icon(154, 8, **{'content-desc': '发送'}), icon(154, 8, clickable='true'),
                     icon(154, 8, **{'context-clickable': 'true'}),
                     icon(154, 8, **{'accessibility-focused': 'true'}),
                     icon(154, 8, **{'resource-id': 'warn'}), icon(154, 8, checkable='true')):
            self.assertNotEqual(screen(edge, 11).state, baseline.state)
        # Same visual signature, but an extra child rules out an inferred
        # disclosure row. A formerly unavailable action is not the same state.
        options = dict(label='书籍列表', disclosure=True)
        closed = screen(icon(154, 8) + icon(164, 18), 11, **options)
        opened = screen(icon(164, 18), 0, **options)
        self.assertEqual(closed.page, opened.page)
        self.assertTrue(closed.choices[1]['reason'])
        self.assertFalse(opened.choices[1]['reason'])
        self.assertNotEqual(closed.state, opened.state)
        danger = screen(icon(154, 8, **{'content-desc':'发送'}), 11)
        self.assertTrue(danger.choices[1]['reason'])

    def test_live_recheck_uses_same_policy(self):
        with tempfile.TemporaryDirectory() as temp:
            phone = Phone(temp, interpreter=navigation_view)
            phone.package = PKG
            original = '<hierarchy>' + node('倒计时 9 秒') + button('帮助') + '</hierarchy>'
            changed = original.replace('9 秒', '8 秒')
            png = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR4nGNg+A8AAQIBAEK+vGgAAAAASUVORK5CYII='
            current = original

            def command(method, suffix, body=None):
                if (method, suffix) == ('GET', '/source'):
                    return current
                if (method, suffix) == ('GET', '/screenshot'):
                    return png
                self.assertEqual((method, suffix), ('POST', '/elements'))
                return [{W3C: 'item'}]

            with patch.object(phone, 'front', return_value=PKG), patch.object(phone, 'cmd', command), \
                    patch.object(phone, 'action') as action, patch('workbench.blind.device.time.sleep'):
                observed, *_ = phone.observe()
                self.assertEqual(observed, navigation_view(original, PKG, PKG))
                current = changed
                phone.operate(observed.choices[0], observed)
                current = changed.replace('class="Button"', 'class="Button" checkable="true"')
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
                  patch.object(phone, '_scoped_source', wraps=phone._scoped_source) as source, patch.object(phone, 'cmd') as cmd,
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
