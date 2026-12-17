"""Exercise the complete paired queue offline with synthetic UiAutomator frames."""
from pathlib import Path
import re
import struct
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
import zlib

from workbench.blind import device
from workbench.blind.common import put, read, sha
from workbench.blind.screen import interpret
from workbench.clone import paired, pair_verify, queue
from workbench.clone.port import HOST, LABEL, PROBE
from test_clone_port import widget


def screenshot(stage, frame):
    """A distinct one-pixel RGB PNG for every capture, including repeated views."""
    def chunk(kind, data):
        return (struct.pack('>I', len(data)) + kind + data +
                struct.pack('>I', zlib.crc32(kind + data)))

    header = struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0)
    scanline = struct.pack('>BBH', 0, stage, frame)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) +
            chunk(b'IDAT', zlib.compress(scanline)) + chunk(b'IEND', b''))


class SyntheticPhone(device.Phone):
    """Retain Phone.action and its on-disk ledger. No RPC or ADB transport."""

    def connect(self, target):
        self.serial, self.package = 'synthetic', HOST
        self.stage = {'first': 1, 'replay': 2}[self.folder.name]
        self.details = dict(target, session_alias=f'{self.stage:018x}')
        self.screen = 'home'
        self.installed = self.created = self.running = False
        self.opens = self.frames = 0
        self.marker, self.value, self.status = 'EMPTY', '', 'READY'
        return self.details

    def front(self):
        return PROBE if self.screen == 'original' else HOST

    def observe(self, launching=False):
        self.frames += 1
        xml, front = self.source(), self.front()
        return (interpret(xml, self.package, front), xml.encode(),
                screenshot(self.stage, self.frames), front)

    def source(self):
        root = ET.Element('hierarchy', rotation='0')
        body = widget(root, 'root', cls='LinearLayout', pkg=self.front())
        if self.screen == 'home':
            widget(body, 'title', 'Clone App')
            widget(body, 'iv_btn_create', cls='ImageButton', desc='添加克隆', click=True)
            widget(body, 'btn_menu', '菜单', 'Button')
            widget(widget(body, 'existing', cls='LinearLayout'), 'tv_name', '既有项')
            if self.created:
                card = widget(body, 'll_main', cls='LinearLayout')
                icon = widget(card, 'iv_logo', cls='ImageView', click=True)
                icon.set('long-clickable', 'true')
                widget(card, 'tv_name', LABEL)
        elif self.screen == 'picker':
            widget(body, 'title', '选择应用程序')
            box = widget(body, 'apps', cls='RecyclerView')
            box.set('bounds', '[0,0][400,400]')
            if self.installed:
                recent = widget(box, 'll_his_list', cls='LinearLayout')
                widget(recent, 'tv_name', LABEL)
                widget(recent, 'iv_btn', cls='ImageButton', click=True)
            section = widget(box, 'section', 'A')
            section.set('bounds', '[0,0][400,40]')
            names = ['Alpha', LABEL] if self.installed else ['Alpha']
            for i, name in enumerate(names):
                row = widget(box, 'app', cls='LinearLayout')
                row.set('bounds', f'[0,{100*i+40}][400,{100*i+140}]')
                y = 100*i+40
                widget(row, 'iv_icon', cls='ImageView').set('bounds', f'[20,{y+10}][80,{y+90}]')
                text = widget(widget(row, 'wrapper', cls='LinearLayout'), 'tv_name', name)
                text.set('bounds', f'[100,{y+20}][280,{y+80}]')
                button = widget(row, 'iv_btn', cls='ImageView', desc='选择', click=True)
                button.set('bounds', f'[300,{y+20}][380,{y+80}]')
        elif self.screen == 'options':
            widget(body, 'et_name', LABEL, 'EditText')
            widget(body, 'name', '名称')
            widget(body, 'icon', '图标')
            widget(body, 'iv_icon', cls='ImageView')
            widget(body, 'iv_btn_clear_name', cls='ImageView')
            widget(body, 'tv_btn_select_icon', '选择图标')
            widget(body, 'tv_btn_ok', '克隆', click=True)
        elif self.screen == 'menu':
            widget(body, 'll_task', '任务管理', 'Button')
        elif self.screen == 'tasks':
            widget(body, 'title', '任务管理')
            if self.running:
                row = widget(body, 'll_main', cls='LinearLayout')
                widget(widget(row, 'sub', cls='LinearLayout'), 'tv_name', LABEL)
                widget(row, 'tv_btn', '停止', 'Button')
            else:
                widget(body, 'tv_empty_tip', '没有运行克隆的应用程序')
        elif self.screen == 'single':
            frame = widget(body, 'fl_main', cls='FrameLayout')
            widget(frame, 'iv_logo', cls='ImageView')
            menu = widget(frame, 'll_menu', cls='LinearLayout')
            item = widget(menu, 'll_btn_delete', cls='LinearLayout', click=True)
            widget(item, 'label', '删除')
        elif self.screen == 'dialog':
            widget(body, 'title', '警告')
            widget(body, 'message', '这将删除CloneApp中应用的所有数据,并且无法恢复。')
            buttons = widget(body, 'buttons', cls='RelativeLayout')
            widget(buttons, 'tv_btn_cancel', '取消', click=True)
            widget(buttons, 'tv_btn_del', '删除', click=True)
        else:
            assert self.screen in ('original', 'clone') and self.installed
            original = self.screen == 'original'
            pid = self.stage * 10 + (0 if original else self.opens)
            marker = 'EMPTY' if original else self.marker
            status = 'READY' if original else self.status
            widget(body, 'process_id', f'{pid:032x}', pkg=PROBE)
            widget(body, 'marker', marker, pkg=PROBE)
            widget(body, 'status', status, pkg=PROBE)
            widget(body, 'input', '' if original else self.value, 'EditText', pkg=PROBE)
            widget(body, 'save', 'Save', 'Button', pkg=PROBE, enabled=marker == 'EMPTY')
            widget(body, 'clear_marker', 'Clear matching test marker', 'Button',
                   pkg=PROBE, enabled=marker != 'EMPTY' and status == 'READY')
        return ET.tostring(root, encoding='unicode')

    def lookup(self, xpath):
        # Match the direct attributes and the card/row witness emitted by PairedPort.
        tree = ET.fromstring(self.source())
        parents = {child: parent for parent in tree.iter() for child in parent}
        direct = re.split(r' and (?:ancestor::|parent::|\./)', xpath)[0]
        attrs = re.findall(r"@([\w-]+)='([^']*)'", direct.replace("not(@displayed='false')", ''))
        assert attrs and '@resource-id=' in direct
        matches = [n for n in parents if all(n.get(k) == v for k, v in attrs)]
        if "not(ancestor-or-self::" in xpath:
            assert "ll_his_list" in xpath
            matches = [n for n in matches if not parents[n].get('resource-id','').endswith('ll_his_list')]
        witness = re.search(r"\.//?\*\[@resource-id='([^']+)' and @text='([^']+)'\]", xpath)
        if witness:
            rid, label = witness.groups()

            def bound(node):
                row = parents[node] if 'ancestor::*[1]' in xpath else node
                return any(n.get('resource-id') == rid and n.get('text') == label for n in row.iter())

            matches = [n for n in matches if bound(n)]
        return [{device.W3C: n.get('resource-id').split('/')[-1]} for n in matches]

    def cmd(self, method, path, payload):
        assert method == 'POST'
        if path == '/elements':
            assert payload['using'] == 'xpath'
            return self.lookup(payload['value'])
        if path == '/execute/sync':
            args = payload['args'][0]
            if payload['script'] == 'mobile: activateApp':
                self.screen = {HOST: 'home', PROBE: 'original'}[args['appId']]
            else:
                assert payload['script'] == 'mobile: longClickGesture'
                assert args['elementId'] == 'iv_logo' and self.screen == 'home' and self.created
                self.screen = 'single'
            return
        if path == '/back':
            assert self.screen in ('clone', 'picker', 'tasks')
            self.screen = 'home'
            return
        _, element, rid, verb = path.split('/')
        assert element == 'element' and self.front() == HOST
        if verb == 'value':
            assert self.screen == 'clone' and rid == 'input' and not self.value
            self.value = payload['text']
            return
        assert verb == 'click'
        if rid == 'tv_btn_ok':
            assert self.installed and not self.created
            self.created = True
        elif rid == 'iv_logo':
            assert self.created and not self.running
            self.opens += 1
            self.running = True
            self.status, self.value = 'READY', ''
        elif rid == 'save':
            assert self.value and self.marker == 'EMPTY'
            self.marker, self.status = self.value, 'SAVED'
        elif rid == 'tv_btn':
            assert self.running
            self.running = False
        elif rid == 'clear_marker':
            assert self.marker == self.value and self.opens == 2
            self.marker, self.value, self.status = 'EMPTY', '', 'CLEARED'
        elif rid == 'tv_btn_del':
            assert self.status == 'CLEARED'
            self.created = self.running = False
        self.screen = {
            ('home', 'iv_btn_create'): 'picker', ('picker', 'iv_btn'): 'options',
            ('options', 'tv_btn_ok'): 'home', ('home', 'iv_logo'): 'clone',
            ('clone', 'save'): 'clone', ('home', 'btn_menu'): 'menu',
            ('menu', 'll_task'): 'tasks', ('tasks', 'tv_btn'): 'tasks',
            ('clone', 'clear_marker'): 'clone', ('single', 'll_btn_delete'): 'dialog',
            ('dialog', 'tv_btn_del'): 'home',
        }[self.screen, rid]


class SyntheticFixture:
    def __init__(self, phone, apk_path, expected_sha):
        self.phone = phone
        self.owned = self.uncertain = False
        assert sha(apk_path.read_bytes()) == expected_sha
        self.receipt = dict(sha256=expected_sha)

    def absent(self):
        assert not self.phone.installed
        self.receipt.update(absent_before=True, host_uid=11000)

    def install(self):
        assert self.receipt['absent_before'] and not self.phone.installed
        self.owned = self.phone.installed = True
        self.receipt.update(uid=10123, installed=True, uid_verified=True,
                            installation_sha256=sha(f'offline-{self.phone.stage}'.encode()))

    def check(self):
        assert self.owned and self.phone.installed

    def remove(self):
        self.check()
        assert not self.phone.created and not self.phone.running
        assert self.phone.marker == 'EMPTY' and not self.phone.value
        self.owned = self.phone.installed = False
        self.receipt.update(removed=True, absent_after=True)


class TestOperatorFlow(unittest.TestCase):
    def test_checkpoint_failure_never_activates_probe_even_during_recovery(self):
        for fault in ('fixture', 'sessions', 'missing', 'duplicate'):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root/'device.lock').touch()
                apk = root/'fixture.apk'
                apk.write_bytes(b'offline')
                apk.with_suffix('.apk.sha256').write_text(sha(b'offline'))
                target = dict(package=HOST, app_version='4.1.0', version_code='763')
                stage = 'replay' if fault == 'duplicate' else 'first'
                activations = []
                class Phone(SyntheticPhone):
                    def cmd(self, method, path, payload):
                        if path == '/execute/sync' and payload.get('script') == 'mobile: activateApp':
                            if payload['args'][0]['appId'] == PROBE:
                                activations.append(self.folder.name)
                        return super().cmd(method, path, payload)
                class Fixture(SyntheticFixture):
                    def install(self):
                        super().install()
                        if fault == 'missing':
                            del self.receipt['installation_sha256']
                        if fault == 'duplicate':
                            self.receipt['installation_sha256'] = sha(b'offline-1')
                failed = []
                def write(path, obj):
                    if not failed and ((fault == 'fixture' and path.name == 'fixture.json')
                            or (fault == 'sessions' and path.name == 'sessions.json'
                                and obj and obj[-1]['fixture'].get('installed'))):
                        failed.append(path.name)
                        raise OSError('simulated write error')
                    put(path, obj)
                def release(phase):
                    put(phase/'session.private.json', dict(closed=True, at=device.now()))
                    return 'confirmed'
                with patch.multiple(paired, APK=apk, Phone=Phone, Fixture=Fixture, release=release,
                                    identify=lambda _: ('synthetic', target), put=write,
                                    enrollment=lambda _: (sha(b'synthetic'), target)):
                    queue.enqueue(root, 'demo', profile='paired')
                    result = queue.work(root, only='demo')
                self.assertEqual((result['phase'], result['status'], result['restored']),
                                 (stage, 'blocked', False))
                self.assertEqual(bool(failed), fault in ('fixture', 'sessions'))
                self.assertNotIn(stage, activations)
                self.assertFalse(read(root/'clone-v1'/'demo'/stage/'fixture.json').get('removed'))

    def test_paired_queue_replays_independently_and_rejects_reused_evidence(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / 'device.lock').touch()
        apk = root / 'clone-probe.apk'
        apk.write_bytes(b'offline test fixture')
        apk.with_suffix('.apk.sha256').write_text(sha(apk.read_bytes()), encoding='ascii')

        def identify(package):
            self.assertEqual(package, HOST)
            return 'synthetic', dict(package=HOST, app_version='4.1.0', version_code='763',
                                     activity=HOST + '/.MainActivity', model='offline', sdk='33')

        def release(phase):
            put(phase / 'session.private.json', dict(closed=True, at=device.now()))
            return 'confirmed'

        folder = root / 'clone-v1' / 'demo'
        with patch.multiple(paired, APK=apk, Phone=SyntheticPhone, identify=identify,
                            release=release, Fixture=SyntheticFixture,
                            enrollment=lambda root: (sha(b'synthetic'), identify(HOST)[1])):
            queue.enqueue(root, 'wrong-phone', profile='paired')
            with patch.object(paired, 'enrollment', return_value=(sha(b'other'), identify(HOST)[1])), \
                    patch.object(paired, 'Phone') as phone:
                wrong = queue.work(root, only='wrong-phone')
                self.assertEqual(wrong['status'], 'blocked')
                self.assertEqual(wrong['error'], '设备或版本与原任务不符')
                phone.assert_not_called()
            queue.enqueue(root, 'no-session', profile='paired')
            with patch.object(SyntheticPhone, 'connect', side_effect=ConnectionRefusedError()), \
                    patch.object(paired, 'release', return_value='not_created'):
                absent = queue.work(root, only='no-session')
                self.assertEqual(absent['status'], 'blocked')
                self.assertTrue(absent['restored'])
                self.assertEqual(absent['cleanup'], 'not_created')

            lost = root/'separate-activate'
            lost.mkdir()
            (lost/'device.lock').touch()
            queue.enqueue(lost, 'activation', profile='paired')
            with patch.object(SyntheticPhone, 'action', side_effect=TimeoutError()) as action:
                interrupted = queue.work(lost, only='activation')
                self.assertEqual(action.call_count, 1)
                self.assertEqual(interrupted['status'], 'blocked')
                self.assertFalse(interrupted['restored'])
            queue.enqueue(root, 'picker-cut', profile='paired')
            with patch('workbench.clone.picker_scan.choose', side_effect=paired.lifecycle.Blocked('裁切受阻')):
                cut = queue.work(root, only='picker-cut')
                self.assertEqual(cut['status'], 'blocked')
                self.assertTrue(cut['restored'])
                path = folder.parent/'picker-cut'/'first'
                self.assertIn('abort_home', read(path/'witnesses.json'))
                self.assertTrue(read(path/'fixture.json')['absent_after'])
            def changed_user(fixture):
                fixture.receipt.update(absent_before=True, host_uid=11000 if fixture.phone.stage == 1 else 1011000)

            queue.enqueue(root, 'changed-user', profile='paired')
            with patch.object(SyntheticFixture, 'absent', changed_user):
                changed = queue.work(root, only='changed-user')
                self.assertEqual(changed['status'], 'blocked')
                self.assertIn('宿主身份变化', changed['error'])
                phase = folder.parent/'changed-user'/'replay'
                self.assertFalse(read(phase/'fixture.json').get('installed'))
                self.assertFalse((phase/'actions.json').exists())
            for bad in ('unconfirmed', 'bad-proof', 'same-install', 'missing-install'):
                def release_or_fail(phase):
                    if phase.name == 'replay':
                        if bad == 'unconfirmed':
                            return 'not_created'
                        if bad in ('same-install', 'missing-install'):
                            # Simulate corrupt installation evidence in both copies,
                            # before the queue seals the index.
                            receipt = read(phase/'fixture.json')
                            self.assertEqual(receipt, read(phase.parent/'sessions.json')[-1]['fixture'])
                            self.assertFalse(receipt.get('removed'))
                            self.assertNotEqual(receipt['installation_sha256'],
                                                read(phase.parent/'first'/'fixture.json')['installation_sha256'])
                            return release(phase)
                        path = phase/'witnesses.json'
                        points = read(path)
                        points['stopped'] = points['running']
                        put(path, points)
                    return release(phase)

                isolated = root / ('separate-'+bad)
                isolated.mkdir()
                (isolated/'device.lock').touch()
                queue.enqueue(isolated, bad, profile='paired')
                def remove_then_corrupt(fixture, remove=SyntheticFixture.remove):
                    remove(fixture)
                    if fixture.phone.stage == 2:
                        if bad == 'same-install':
                            fixture.receipt['installation_sha256'] = sha(b'offline-1')
                        elif bad == 'missing-install':
                            del fixture.receipt['installation_sha256']
                with patch.object(paired, 'release', side_effect=release_or_fail), \
                        patch.object(SyntheticFixture, 'remove', remove_then_corrupt):
                    broken = queue.work(isolated, only=bad)
                self.assertEqual(broken['status'], 'blocked')
                if bad == 'unconfirmed':
                    self.assertEqual(broken['cleanup'], 'unknown')
                    self.assertFalse(broken['restored'])
                    queue.enqueue(isolated, 'later', profile='paired')
                    with patch.object(paired, 'Phone') as phone:
                        with self.assertRaisesRegex(RuntimeError, '清理未确认'):
                            queue.work(isolated, only='later')
                        phone.assert_not_called()
                record = read(isolated/'clone-v1'/bad/'cases.json')['cases'][-1]
                self.assertEqual(record['status'], 'blocked')
                self.assertFalse(record['replay']['passed'])
                self.assertEqual(read(isolated/'clone-v1'/bad/'progress.json')['counts']['replay'], 10)
            from workbench.console import Console
            from workbench.clone import deepseek, deputy
            import json
            opinion = dict(focus='L10', diagnosis='需要复查重开前后的进程差异',
                           counterexample='若进程没有变化，可能读到旧界面',
                           check='对照停止前后的两次进程记录')
            response = dict(http_status=200, model='deepseek-flash', route=deepseek.ROUTE,
                            usage={}, response_sha256='a'*64, content=json.dumps(opinion))
            # Exercise a pinned synthetic package as well as the checkout path above.
            (root/'SOURCE_COMMIT').write_text('a'*40 + '\n')
            (root/'workbench').mkdir()
            for filename in ('console.py','console.html','__main__.py'):
                (root/'workbench'/filename).write_bytes((paired.ROOT/'workbench'/filename).read_bytes())
            self.enterContext(patch.object(paired, 'ROOT', root))
            before_return = paired.PairedPort._before_saved_return
            def once_on_late_front(port):
                if port.phone.stage != 1:
                    return before_return(port)
                from test_paired_port import diagnostic
                timeout = diagnostic()
                # SyntheticPhone.source() itself calls front() when building
                # its fixture. Keep those internal calls off the RPC sequence.
                xml = port.phone.source()
                with patch.dict('os.environ', AT01_ADB='/test/adb', ANDROID_HOME='', ANDROID_SDK_ROOT=''), \
                     patch.object(port.phone, 'front', side_effect=[HOST, timeout, HOST, HOST]), \
                     patch.object(port.phone, 'source', return_value=xml) as reads:
                    before_return(port)
                    self.assertEqual(reads.call_count, 2)

            with Console(root) as console, \
                    patch.object(paired.PairedPort, '_before_saved_return', once_on_late_front), \
                    patch.object(deepseek, 'call', return_value=response) as review:
                key = console.submit(None)
                console.worker.join(timeout=30)
                self.assertFalse(console.worker.is_alive())
                folder = root/'clone-v1'/key
                task = read(folder/'task.json')
                self.assertEqual(read(folder/'submission.json')['origin'], 'console')

        if task.get('error') == '证据复核失败':
            # Surface the precise failing assertion in CI, even after queue finalization.
            task.update(status='running', exit_code=2)
            del task['ended'], task['artifacts']
            put(folder / 'task.json', task)
            pair_verify.check(folder, running=True)
            self.fail('Queue rejected the evidence')
        if task['status'] != 'verified':
            progress = folder / 'progress.json'
            self.fail((task, read(progress) if progress.exists() else None))
        self.assertEqual(task['exit_code'], 0)
        self.assertTrue(task['restored'])
        self.assertEqual(task['cleanup'], 'confirmed')
        self.assertEqual(read(folder / 'progress.json')['counts'], dict(first=11, replay=11))
        first, replay = read(folder / 'sessions.json')
        self.assertNotEqual(first['alias'], replay['alias'])
        self.assertEqual(read(folder/'first'/'witnesses.json')['return_recheck'],
                         read(folder/'first'/'observations.json')[7]['before'])
        self.assertNotIn('return_recheck', read(folder/'replay'/'witnesses.json'))
        self.assertEqual([a['action'] for a in read(folder/'first'/'actions.json')],
                         [a['action'] for a in read(folder/'replay'/'actions.json')])
        self.assertNotEqual(first['token'], replay['token'])
        self.assertNotEqual(first['fixture']['installation_sha256'], replay['fixture']['installation_sha256'])
        self.assertEqual(len(read(folder / 'evidence.json')['bindings']), 22)
        self.assertEqual(pair_verify.verify(folder, console=True), 0)
        review.assert_called_once()
        self.assertEqual(deputy.verify(folder), 0)
        self.assertEqual(read(folder/'deputy.json')['result'], opinion)
        from workbench.clone import delivery
        self.enterContext(patch.object(paired, 'APK', apk))
        packet, code = delivery.review(folder)
        self.assertEqual(code, 0)
        (root/'SOURCE_COMMIT').write_text('b'*40 + '\n')
        self.assertEqual(delivery.review(folder)[1], 2)
        (root/'SOURCE_COMMIT').write_text('a'*40 + '\n')
        self.assertEqual((packet['pair_exit'], packet['deputy_exit']), (0, 0))
        for name in ('first', 'replay'):
            self.assertEqual(len(packet[name]['steps']), 11)
        self.assertEqual(packet['first']['pairs'] + packet['replay']['pairs'], packet['png'])
        self.assertEqual(packet['png'], packet['xml'])
        for hidden in (key, first['alias'], replay['token'], opinion['diagnosis'], task['device_key']):
            self.assertNotIn(hidden, str(packet))
        progress = folder/'progress.json'
        original = progress.read_bytes()
        changed_progress = read(progress)
        changed_progress['steps']['first']['L03'] = 'blocked'
        put(progress, changed_progress)
        self.assertEqual(deputy.verify(folder), 2)
        progress.write_bytes(original)
        self.assertEqual(deputy.verify(folder), 0)

        # Rehash a conflicting deletion message through every index. An unrelated
        # confirmation must fail even where every file digest now agrees.
        import copy
        index_file = folder/'evidence.json'
        points_file = folder/'replay'/'witnesses.json'
        frames_file = folder/'frames.json'
        stem = read(points_file)['delete_dialog']['name']
        raw = folder/(stem+'.xml')
        backup = {path: path.read_bytes() for path in
                  (raw, points_file, index_file, frames_file, folder/'task.json')}
        try:
            raw.write_bytes(backup[raw].replace('应用的所有数据'.encode(), '所有应用的数据'.encode()))
            frames = read(frames_file)
            next(f for f in frames if f['name'] == stem)['xml'] = sha(raw.read_bytes())
            put(frames_file, frames)
            points = read(points_file)
            points['delete_dialog']['xml'] = sha(raw.read_bytes())
            put(points_file, points)
            index = read(index_file)
            index['files']['replay/witnesses.json'] = sha(points_file.read_bytes())
            index['frames'] = sha(frames_file.read_bytes())
            put(index_file, index)
            changed = copy.deepcopy(task)
            for path in (index_file, frames_file):
                changed['artifacts'][path.name] = sha(path.read_bytes())
            put(folder/'task.json', changed)
            with self.assertRaisesRegex(paired.lifecycle.Blocked, '单项删除警告'):
                pair_verify.check(folder)
        finally:
            for path, data in backup.items():
                path.write_bytes(data)

        # Recompute even the enclosing digests. A matching home screen from the
        # wrong session must still be rejected by the semantic evidence checks.
        path = folder / 'replay' / 'witnesses.json'
        witnesses = read(path)
        witnesses['baseline'] = read(folder / 'first' / 'witnesses.json')['baseline']
        put(path, witnesses)
        index = read(folder / 'evidence.json')
        index['files']['replay/witnesses.json'] = sha(path.read_bytes())
        put(folder / 'evidence.json', index)
        task['artifacts']['evidence.json'] = sha((folder / 'evidence.json').read_bytes())
        put(folder / 'task.json', task)
        self.assertEqual(pair_verify.verify(folder), 2)
