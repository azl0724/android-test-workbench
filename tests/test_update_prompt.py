"""T038 · launch-only prompt handling, synthetic hierarchies and fake RPCs."""
import base64
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import test_blocked_launch as blocked
import test_ondevice as paired
from test_capture_drift import PKG, PNG, STABLE, page
from workbench.blind.common import read, sha
from workbench.blind.device import OutsideTarget, W3C
from workbench.blind.screen import navigation_view, dismiss_update, interpret
from workbench.blind.verify import verify
from workbench.clone import exploration, queue


def button(label, rid, extra=''):
    return (f'<node package="{PKG}" class="Button" enabled="true" displayed="true" '
            f'resource-id="{PKG}:id/{rid}" text="{label}" clickable="true" {extra}/>')


def popup():
    return (f'<hierarchy><node package="{PKG}" resource-id="{PKG}:id/upgrade_dialog">'
            f'<node package="{PKG}" text="发现新版本"/><node package="{PKG}" text="约 4 秒下载"/>'
            + button('立即升级', 'update_accept') +
            button('\ue001', 'update_close', 'content-desc="关闭升级提示"') + '</node></hierarchy>')


def read_prompt(xml):
    return dismiss_update(navigation_view(xml, PKG, PKG))


class Match(unittest.TestCase):
    def test_general_policy_does_not_change(self):
        xml = popup()
        view = navigation_view(xml, PKG, PKG)
        self.assertEqual(len(view.choices), 2)
        self.assertTrue(all(c['reason'] for c in view.choices))
        self.assertIsNone(dismiss_update(interpret(xml, PKG, PKG)))
        action = dismiss_update(view)
        self.assertEqual(action['key'], view.choices[1]['key'])
        self.assertNotIn(action, view.choices)
        self.assertIsNone(read_prompt(page('关闭')))
        self.assertIsNone(read_prompt(page('关闭升级提示')))
        self.assertIsNone(dismiss_update(navigation_view(xml, PKG, 'other')))

    def test_version_notes_and_tab_strip(self):
        self.assertTrue(read_prompt(popup().replace('发现新版本', '新版本修复了已知问题')
                                    .replace('关闭升级提示', '关闭弹窗按钮')))
        for rid in ('bottom_tab', 'main_tab_category', 'tab_item', 'category_tab_text'):
            view = navigation_view('<hierarchy>'+button('分类', rid)+'</hierarchy>', PKG, PKG)
            self.assertFalse(view.choices[0]['reason'])

    def test_no_generic_close_or_inferred_permission(self):
        for old, new in [
            ('立即升级', '立即购买'), ('立即升级', '立即升级并支付'), ('关闭升级提示', '关闭账号'),
            ('关闭升级提示', '接受并关闭'), ('关闭升级提示', '关闭后不再提示'),
            ('立即升级', '同意'), ('发现新版本', '不升级将无法继续使用'), ('发现新版本', '强制更新'), ('发现新版本', '用户协议'),
            ('发现新版本', '退出'), ('发现新版本', '隐私政策'), ('发现新版本', '登录'),
            ('update_close', 'close'), ('update_close', 'update_close_accept'),
            ('update_close', 'update_close_pay'), ('update_close', 'update_close_agree'),
            ('update_close', 'update_accept'), ('update_close', 'update_close_install'),
            ('upgrade_dialog', 'upgrade_dialog_send'), ('upgrade_dialog', 'account_update'),
            ('\ue001','删除'), ('Button','CheckBox'), ('displayed="true"', 'displayed="false"'),
            ('enabled="true"','enabled="false"'), ('clickable="true"', 'clickable="true" editable="true"'),
            ('clickable="true"', 'clickable="true" long-clickable="true"'),
            ('</hierarchy>', button('帮助', 'help')+'</hierarchy>')]:
            with self.subTest(new=new):
                xml = popup().replace(old,new)
                self.assertIsNone(read_prompt(xml))


class Launch(unittest.TestCase):
    setUp = paired.OnDevice.setUp

    def reply(self, method, path, body, timeout):
        if path.endswith('/elements'):
            self.assertIn('update_close', body['value'])
            self.assertNotIn('update_accept', body['value'])
            self.calls.append('lookup')
            return [{W3C: 'negative'}]
        if path.endswith('/element/negative/click'):
            self.calls.append('close')
            return None
        return paired.OnDevice.reply(self, method, path, body, timeout)

    def set_prompt(self, after, fresh=None):
        xml = popup()
        self.sources = iter([xml]*6 + [fresh or xml] + [after]*6)
        self.responses = [paired.pair(xml, xml), paired.pair(after, after)]

    def test_only_a_proven_late_prompt_can_replace_an_early_safe_probe(self):
        self.sources = iter([page('帮助'), popup()] + [STABLE]*6)
        self.responses = [paired.pair(popup(), popup()), paired.pair(STABLE, STABLE)]
        self.engine.open_root('探索')
        self.assertEqual(self.calls.count('close'), 1)
        self.assertEqual(len(self.requests), 2)

    def test_still_present_never_clicks_twice(self):
        self.set_prompt(popup())
        self.engine.discover()
        self.assertIn('升级提示仍在', self.run_data['end'])
        self.assertEqual(self.calls.count('close'), 1)
        self.assertEqual(self.calls.count('/execute/sync'), 1)
        self.assertEqual(self.calls.count('pair'), 2)
        self.assertEqual(len(self.run_data['frames']), 2)

    def test_recheck_risk_and_consume_even_on_failure(self):
        self.set_prompt(STABLE, popup().replace('关闭升级提示', '关闭账号'))
        with self.assertRaises(OutsideTarget):
            self.engine.open_root('探索')
        with self.assertRaises(OutsideTarget):
            self.phone.operate(read_prompt(popup()), self.engine.current)
        self.assertNotIn('close', self.calls)
        self.assertEqual(self.calls.count('lookup'), 1)

    def test_stale_or_unlaunched_source_is_not_authority(self):
        current = navigation_view(popup(), PKG, PKG)
        with self.assertRaises(OutsideTarget):
            self.phone.operate(dismiss_update(current), current)
        self.assertFalse(self.calls)

    def test_no_second_click_or_launch_when_post_view_drifts(self):
        self.set_prompt(STABLE)
        self.responses[-1] = paired.pair(STABLE, page('变化'))
        with self.assertRaises(OutsideTarget):
            self.engine.discover()
        self.assertEqual(self.calls.count('close'), 1)
        self.assertEqual(self.calls.count('/execute/sync'), 1)
        self.assertEqual(len(self.requests), 2)


# A complete local queue, actual worker, independent session, proof and export.
# The prompt can recur on one replay and be absent on the next.
DRIVER = blocked.FAKE.split('device.rpc =')[0] + """
device.require_capture_assistants = lambda serial, guard: None
device.focus_snapshot = lambda *args: 'ready'
pages = json.loads(sys.argv.pop())
sessions = launches = 0
screen = 0
def reply(method, path, body=None, timeout=None):
    global sessions, launches, screen
    if path == '/status':
        return {'ready':True}
    if path == '/session':
        sessions += 1
        return {'sessionId':'fake'+str(sessions)}
    if method == 'DELETE':
        return None
    if path.endswith('/appium/settings'):
        return {'waitForIdleTimeout':100}
    if path.endswith('/current_package'):
        return target['package']
    if path.endswith('/source'):
        return pages[screen]
    if path.endswith('/elements'):
        needle = ['update_close', '商品分类', '商品详情'][screen]
        assert needle in body['value'] and 'update_accept' not in body['value']
        return [{device.W3C:'item'}]
    if path.endswith('/element/item/click'):
        screen += 1
        return None
    if path.endswith('/execute/sync') and body['script'] == device.PAIR_SCRIPT:
        device.time.sleep(.025)
        return dict(schema=1, request_id=body['args'][0]['request_id'],
                    before=pages[screen], after=pages[screen],
                    image='%s', interval_ms=10, bitmap_ms=4, encode_ms=5)
    if path.endswith('/execute/sync') and body['script'] == 'mobile: startActivity':
        launches += 1
        screen = 0 if launches in (1, 2, 4) else 1
        return None
    raise AssertionError('unexpected RPC')
device.rpc = reply
runpy.run_module('workbench.blind.worker', run_name='__main__')
""" % base64.b64encode(PNG).decode()


class Queue(unittest.TestCase):
    reexport = blocked.BlockedLaunch.reexport

    def test_preparation_is_not_a_feature_or_a_frozen_prerequisite(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root/'device.lock').touch()
        key = 'ex-'+'e'*16
        model = dict(model='fixture', sdk='34')
        target = dict(**model, package=PKG, activity=PKG+'/.Start', app_version='1', version_code='2')
        mode = dict(explore_only=True, capture_mode='paired-v1')
        queue.enqueue(root, key, 'explore', origin='console', package=PKG, **mode)
        self.folder = root/'clone-v1'/key
        pages = [popup(), page('商品分类'), page('商品详情'), page('加购')]
        launch = subprocess.run

        def simulate(command, **options):
            pos = command.index('-m')
            script = command[:pos] + ['-c', DRIVER] + command[pos + 2:]
            return launch(script + [json.dumps(pages), 'ok', json.dumps(target)], timeout=65, **options)

        with patch.object(exploration, 'enrollment', return_value=(sha(b'fixture'), model)), \
             patch.object(exploration, 'identify', return_value=('fixture', target)), \
             patch.object(exploration.subprocess, 'run', side_effect=simulate):
            result = queue.work(root, only=key, **mode)
        run = read(self.folder/'run.json')
        self.assertEqual(result['status'], 'completed', (result['error'], run['end'], run.get('error')))
        self.assertEqual(result['cleanup'], 'confirmed')
        summary = verify(self.folder)
        self.assertEqual((summary['passed'],summary['depth'],summary['uncovered']), (2,2,1))
        self.assertEqual([e['label'] for e in run['events'][:4]],
                         ['launch','关闭升级提示','商品分类','商品详情'])
        self.assertEqual(sum('preparation' in e for e in run['events']), 3)
        self.assertEqual([row['entry']['label'] for row in run['entries']], ['商品分类','商品详情','加购'])
        self.assertEqual(len(run['sessions']), 2)
        for change in (dict(entry_key='forged'), dict(preparation=True), dict(stage='返回')):
            forged = deepcopy(run)
            forged['events'][1].update(change)
            self.reexport(forged)
            with self.assertRaises(RuntimeError):
                verify(self.folder)
