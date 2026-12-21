"""Only synthetic files, process tickets and receipts. No service, device or signals."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import mac_start as m


class Fake:
    scope = 'fixed'

    def __init__(self):
        self.live = {'old': [30, 'original']}
        self.history = []
        self.busy = False
        self.fail = None

    def prepare(self, *, capture_mode=None):
        return dict(scope=self.scope, old=self.live['old'], alias='sample',
                    inode=[17, 21], original='frozen-service')

    def guard(self, role, state):
        m.check(not self.busy and self.live[role] == state[role], 'busy or reused')

    def stop(self, role, state):
        self.guard(role, state)
        del self.live[role]
        self.history.append('-'+role)

    def gone(self, role, state):
        return role not in self.live

    def vacant(self, role, state):
        m.check(set(self.live) == ({'driver'} if role == 'console' else set()), 'conflict')

    def spawn(self, role, state):
        if self.fail == role:
            raise m.NoChild('exec')
        self.history.append('+'+role)
        self.live[role] = [100+len(self.history), 'fresh']
        return self.live[role]

    def ready(self, role, state):
        self.guard(role, state)

    def check_exit(self, state):
        m.check('driver' not in self.live, 'not gone')

    def drain(self, state):
        self.guard('console', state)


class TestHandoff(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.record = self.root/'record'
        self.host = Fake()
        self.flow = m.Handoff(self.host, self.record)

    def reopen(self):
        return m.Handoff(self.host, self.record)

    def test_normal_recovery_is_readback_only(self):
        self.flow.start(lambda: self.assertEqual(self.reopen().s['phase'], 'console'))
        self.reopen().recover()
        self.assertEqual(self.host.history, ['-old', '+driver', '+console', '-console', '-driver', '+old'])
        self.assertEqual(self.record.stat().st_mode & 0o777, 0o600)

    def prepare_capture(self):
        self.host.p = {key: self.root/key for key in m.PATHS}
        self.host.p['driver'].write_text(m.DRIVER_READY)
        log_filter = self.host.p['bundle']/'scripts/capture_log.js'
        log_filter.parent.mkdir(parents=True)
        log_filter.write_bytes(Path(m.__file__).with_name('capture_log.js').read_bytes())
        return log_filter

    def test_device_capture_requires_checked_exploration_handoff(self):
        path = self.prepare_capture()
        with patch.dict(m.os.environ, ATW_CAPTURE_MODE='unsupported'), self.assertRaises(m.Hold):
            self.flow.start(None, explore_only=True)
        with patch.dict(m.os.environ, ATW_CAPTURE_MODE='paired-v1'):
            approved = path.read_bytes()
            path.write_text('other')
            with self.assertRaises(m.Hold):
                self.flow.start(None, explore_only=True)
            self.assertFalse(self.host.history)
            path.write_bytes(approved)
            self.host.p['driver'].write_text('stock')
            with self.assertRaises(m.Hold):
                self.flow.start(None, explore_only=True)
            self.assertFalse(self.host.history)
            self.flow.start(lambda: self.assertNotIn('capture_mode', self.reopen().s))
            self.host.p['driver'].write_text(m.DRIVER_READY)
            self.reopen().start(lambda: self.assertEqual(self.reopen().s['capture_mode'], 'paired-v1'),
                                explore_only=True)
        self.assertEqual(self.reopen().s['phase'], 'restored')
        self.assertEqual(set(self.host.live), {'old'})
        self.assertEqual(self.reopen().s['capture_mode'], 'paired-v1')
        data = dict(active=None, tasks=[], deepseek=False, explore_only=True)
        with self.assertRaises(m.Hold):
            m.drained(data, explore_only=True, capture_mode='paired-v1')
        data['capture_mode'] = 'paired-v1'
        m.drained(data, explore_only=True, capture_mode='paired-v1')
        with self.assertRaises(m.Hold):
            m.drained(data, explore_only=True)
        with self.assertRaises(m.Hold):
            m.exploration_only(dict(capture_mode='paired-v1'))

    def test_capture_driver_path_and_environment_are_scoped(self):
        path = self.prepare_capture()
        host = m.Mac.__new__(m.Mac)
        host.p, host.env, host.proc = self.host.p, m.SYSTEM.copy(), {}
        state = dict(alias='test', log='dedicated.log', explore_only=True, capture_mode='paired-v1')
        with self.assertRaisesRegex(m.Hold, '设备端采集驱动'):
            host.prepare()
        with patch.object(m, 'STORE', self.root), patch.object(m, 'token'), \
                patch.dict(m.os.environ, ATW_CAPTURE_MODE='paired-v1', APPIUM_HOME='untrusted'), \
                patch.object(m.subprocess, 'Popen') as start:
            for role in ('driver', 'console', 'old'):
                host.spawn(role, state)
                argv = start.call_args.args[0]
                env = start.call_args.kwargs['env']
                self.assertEqual('ATW_CAPTURE_MODE' in env, role == 'console')
                self.assertEqual('APPIUM_HOME' in env, role == 'driver')
                self.assertEqual('AT01_APPIUM_PORT' in env, role == 'console')
                self.assertEqual('--require' in argv, role == 'driver')
                if role == 'driver':
                    self.assertEqual(argv[1:3], ['--require', str(path)])
                    self.assertEqual(env['APPIUM_HOME'], str(host.p['appium_home']))
                    self.assertIn('14723', argv)
                elif role == 'console':
                    self.assertEqual(env['ATW_CAPTURE_MODE'], 'paired-v1')
                    self.assertEqual(env['AT01_APPIUM_PORT'], '14723')
                    self.assertIn('--explore-only', argv)
        self.assertNotIn('--require', host.command('driver', dict(explore_only=True))[0])

    def test_device_capture_driver_marker_is_required_exactly_once(self):
        self.prepare_capture()
        host = m.Mac.__new__(m.Mac)
        host.p = self.host.p
        state = dict(driver=[101], log='driver.log', explore_only=True, capture_mode='paired-v1')
        base = '[Appium] Requiring driver at ' + str(host.p['driver']) + '\n'
        with patch.object(m, 'listener', return_value=101), patch.object(host, 'ticket', return_value=[101]), \
                patch.object(m, 'get', return_value={'value': {'ready': True}}), \
                patch.object(host, 'log_idle') as logs, patch.object(m, 'quiet'):
            for suffix in ('', m.DRIVER_READY+'x\n', (m.DRIVER_READY+'\n')*2):
                logs.return_value = base + suffix
                with self.assertRaises(m.Hold):
                    host.driver(state)
            logs.return_value = base + m.DRIVER_READY+'\n'
            host.driver(state)
            logs.return_value = base
            del state['capture_mode']
            host.driver(state)

    def test_capture_log_filter_keeps_lifecycle_without_data(self):
        path = self.prepare_capture()
        lines = ('[Appium] Welcome to Appium v2\n[Appium] Requiring driver at /approved/index.js\n'
                 + m.DRIVER_READY + '\n[Appium] Appium REST http interface listener started on loopback\n'
                 '[HTTP] --> POST /session {"token":"PRIVATE"}\n'
                 '[Appium] New AndroidUiautomator2Driver session created successfully, session aabb added to master session list\n'
                 '[aabb][HTTP] <-- POST /session 200 50 ms PRIVATE\n'
                 '[aabb][HTTP] --> POST /session/aabb/execute/sync PRIVATE\n'
                 '[aabb][Proxy] Got response with status 200: PRIVATE' + 'x'*20000 + '\n'
                 '[aabb][HTTP] <-- POST /session/aabb/execute/sync 200 PRIVATE\n'
                 '[aabb][HTTP] --> DELETE /session/aabb PRIVATE\n'
                 "[aabb][Appium] Removing session 'aabb' from our master session list\n"
                 '[aabb][HTTP] <-- DELETE /session/aabb 200 PRIVATE\n')

        def filtered(text):
            code = ("const b=require('fs').readFileSync(0);"
                    "for(let i=0;i<b.length;i+=27)process.stdout.write(b.subarray(i,i+27));"
                    "process.stderr.write('PRIVATE\\n');")
            return m.subprocess.run(['node', '--require', str(path), '-e', code], check=True, input=text,
                                    text=True, stdout=m.subprocess.PIPE, stderr=m.subprocess.STDOUT).stdout

        log = filtered(lines)
        self.assertNotIn('PRIVATE', log)
        self.assertLess(len(log), 500)
        self.assertIn('[Appium] Requiring driver at /approved/index.js', log)
        self.assertIn(m.DRIVER_READY, log)
        m.trace_idle(log)
        with self.assertRaises(m.Hold):
            m.trace_idle(filtered(lines.split('Removing')[0]))
        self.assertIn('ATW_CAPTURE_AUDIT_INVALID', filtered('[HTTP] --> POST /session/?bad PRIVATE\n'))

    def test_busy_before_stop(self):
        self.host.busy = True
        with self.assertRaises(m.Hold):
            self.flow.start(None)
        self.assertFalse(self.host.history)

    def test_delegate_wait_and_reopen(self):
        with self.assertRaises(m.Hold):
            self.flow.start(lambda: setattr(self.host, 'busy', True))
        self.assertEqual(set(self.host.live), {'console', 'driver'})
        with self.assertRaises(m.Hold):
            self.reopen().start(None)
        self.host.busy = False
        self.reopen().recover()
        self.assertEqual(set(self.host.live), {'old'})

    def test_pid_reuse(self):
        with self.assertRaises(m.Hold):
            self.flow.start(lambda: self.host.live.update(console=[103, 'other']))
        self.assertEqual(self.host.history[-1], '+console')

    def test_exec_failure_restore(self):
        for role in ('driver', 'console'):
            self.host.fail = role
            with self.assertRaises(m.NoChild):
                self.reopen().start(None)
            self.assertEqual(set(self.host.live), {'old'})

    def test_unknown_never_redispatched(self):
        with patch.object(self.host, 'spawn', side_effect=OSError):
            with self.assertRaises(m.Hold):
                self.flow.start(None)
        with self.assertRaises(m.Hold):
            self.reopen().recover()
        self.assertEqual(self.host.history, ['-old'])

    def test_failed_intent_write_no_stop(self):
        with patch.object(m, 'atomic', side_effect=OSError):
            with self.assertRaises(OSError):
                self.flow.start(None)
        self.assertFalse(self.host.history)

    def test_interrupt_restores(self):
        with self.assertRaises(KeyboardInterrupt):
            self.flow.start(lambda: self.fail_interrupt())
        self.assertEqual(set(self.host.live), {'old'})

    def fail_interrupt(self):
        raise KeyboardInterrupt

    def test_lock_identity(self):
        mac = m.Mac.__new__(m.Mac)
        mac.lock = self.root/'dummy'
        mac.lock.touch()
        state = dict(inode=mac.inode())
        with patch.object(m, 'lsof', return_value=['p77', 'lW']):
            mac.lock_owner(state, 77)
            with self.assertRaises(m.Hold):
                mac.lock_owner(state, 78)
            mac.lock.rename(self.root/'former')
            mac.lock.touch()
            with self.assertRaises(m.Hold):
                mac.lock_owner(state, 77)

    def test_deputy(self):
        task = dict(status='verified', review_consent=True, active=False, deputy={})
        data = dict(tasks=[task], deepseek=True, active=None)
        for status in ('running', 'unknown', 'invalid', 'pending'):
            task['deputy']['status'] = status
            with self.assertRaises(m.Hold):
                m.drained(data)
        task['deputy']['status'] = 'completed'
        m.drained(data)

    def test_disk_activity(self):
        folder = self.root/'exploration'/'sample'
        folder.mkdir(parents=True)
        for status in ('queued', 'running', 'unexpected'):
            m.atomic(folder/'task.json', m.canonical(dict(status=status)))
            with self.assertRaises(m.Hold):
                m.idle_queue(self.root)
        m.atomic(folder/'task.json', m.canonical(dict(status='completed', cleanup='confirmed')))
        m.idle_queue(self.root)
        m.atomic(folder/'session.private.json', b'{}')
        with self.assertRaises(m.Hold):
            m.idle_queue(self.root)

    def test_session_trace(self):
        trace = ('Welcome to Appium\nAppium REST http interface listener started\n--> POST /session {}\n'
                 'New driver session created successfully, session aabb\n'
                 '<-- POST /session 200 OK\n--> DELETE /session/aabb {}\n'
                 'Removing session aabb from session list\n<-- DELETE /session/aabb 200 OK\n')
        m.trace_idle(trace)
        for bad in (trace.split('Removing')[0], trace.replace('Removing session aabb', 'Removing session cc'),
                    trace.replace('200', '500'), trace+trace, ''):
            with self.assertRaises(m.Hold):
                m.trace_idle(bad)

    def test_report_no_handoff(self):
        report = self.root/'report.html'
        report.touch()
        m.atomic(self.root/'paths.json', m.canonical(dict(report=str(report))))
        with patch.object(m, 'STORE', self.root), patch('builtins.input', return_value='1'), \
                patch.object(m, 'Mac') as host, patch.object(m.subprocess, 'run') as call, \
                patch.object(m.os, 'umask'):
            m.main()
            host.assert_not_called()
            call.assert_called_once_with(['/usr/bin/open', report.as_uri()], check=True)

    def test_exact_console(self):
        host = m.Mac.__new__(m.Mac)
        host.p = {key: self.root/key for key in m.PATHS}
        argv, cwd = host.command('console', {})
        self.assertEqual(argv[1:6], ['-B', '-m', 'workbench', 'console', '--deepseek'])
        self.assertEqual(cwd, host.p['bundle'])
        self.assertIn('--no-open', argv)

    def test_exploration_console_uses_durable_mode(self):
        host = m.Mac.__new__(m.Mac)
        host.p = {key: self.root/key for key in m.PATHS}
        def check_running():
            state = self.reopen().s
            self.assertTrue(m.exploration_only(state))
            argv, _ = host.command('console', state)
            self.assertIn('--no-deepseek', argv)
            self.assertIn('--explore-only', argv)
            self.assertNotIn('--deepseek', argv)
            self.assertIn('--no-open', argv)
            self.host.busy = True
        with self.assertRaises(m.Hold):
            self.flow.start(check_running, explore_only=True)
        self.host.busy = False
        self.reopen().recover()
        self.assertEqual(set(self.host.live), {'old'})
        self.assertTrue(self.reopen().s['explore_only'])
        self.reopen().start(lambda: self.assertFalse(m.exploration_only(self.reopen().s)))
        with self.assertRaises(m.Hold):
            host.command('console', {'explore_only': 1})

    def test_exploration_must_match_service_mode_and_prior_cleanup(self):
        data = dict(active=None, tasks=[], deepseek=False, explore_only=True)
        m.drained(data, explore_only=True)
        with self.assertRaises(m.Hold):
            m.drained(data)
        for changes in (dict(explore_only=1), dict(deepseek=True), dict(active='ui-busy'),
                        dict(tasks=[dict(status='running', active=True)])):
            with self.assertRaises(m.Hold):
                m.drained(dict(data, **changes), explore_only=True)
        with patch.object(m.subprocess, 'run') as call, patch('builtins.input'), patch('builtins.print'):
            m.interact(True)
            call.assert_called_once_with(['/usr/bin/open', f'http://127.0.0.1:{m.PORT["console"]}/#explore'], check=True)

    def test_dead_console_resume_without_resignal(self):
        with self.assertRaises(m.Hold):
            self.flow.start(lambda: setattr(self.host, 'busy', True))
        self.host.busy = False
        del self.host.live['console']
        self.reopen().recover()
        self.assertNotIn('-console', self.host.history)
        self.assertEqual(self.host.history[-2:], ['-driver', '+old'])

    def test_exit_not_confirmed_no_restore_or_resignal(self):
        with patch.object(self.host, 'check_exit', side_effect=m.Hold('unknown')):
            with self.assertRaises(m.Hold):
                self.flow.start(lambda: None)
        self.assertEqual(self.reopen().s['phase'], 'stop:driver')
        self.assertNotIn('+old', self.host.history)
        self.reopen().recover()
        self.assertEqual(self.host.history.count('-driver'), 1)

    def test_changed_scope(self):
        self.flow.start(lambda: None)
        self.host.scope = 'other'
        with self.assertRaises(m.Hold):
            self.reopen().recover()

    def test_checked_switch_preserves_prior_record_and_cannot_steal_live_handoff(self):
        self.flow.start(lambda: None)
        previous = self.record.read_bytes()
        self.host.scope = 'approved-new-console'
        before = list(self.host.history)
        self.reopen().preflight()
        self.assertEqual(self.host.history, before)
        self.assertEqual(self.record.read_bytes(), previous)
        self.assertEqual(list(self.root.iterdir()), [self.record])
        current = self.reopen()
        def during():
            self.assertEqual(self.reopen().s['phase'], 'console')
            with self.assertRaises(m.Hold):
                self.reopen().preflight()
        current.start(during)
        saved = self.root/('handoff-restored-'+m.digest(previous)+'.json')
        self.assertEqual(saved.read_bytes(), previous)
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.reopen().s['scope'], self.host.scope)
        self.reopen().recover()

    def test_mismatched_original_or_archive_stops_before_signalling(self):
        self.flow.start(lambda: None)
        self.host.scope = 'next'
        before = list(self.host.history)
        original = self.record.read_bytes()
        for field in ('inode', 'alias', 'original'):
            changed = dict(self.host.prepare(), **{field: 'other'})
            with patch.object(self.host, 'prepare', return_value=changed), self.assertRaises(m.Hold):
                self.reopen().start(None)
        backup = self.root/('handoff-restored-'+m.digest(original)+'.json')
        m.atomic(backup, b'conflict')
        with self.assertRaises(m.Hold):
            self.reopen().start(None)
        self.assertEqual(backup.read_bytes(), b'conflict')
        self.assertEqual(self.host.history, before)
        self.assertEqual(self.record.read_bytes(), original)

    def test_console_launch_instructions_require_no_checkbox(self):
        with patch.object(m.subprocess, 'run') as opened, patch('builtins.input') as prompt, patch('builtins.print') as output:
            m.interact()
        opened.assert_called_once()
        prompt.assert_called_once()
        hint = output.call_args.args[0]
        self.assertIn('填好包名后点「开始探索」', hint)
        self.assertNotIn('确认', hint)
        self.assertNotIn('勾选', hint)

    def test_preflight_on_desktop_does_not_switch_services_or_submit(self):
        m.atomic(self.root/'paths.json', b'{}')
        with patch.object(m, 'STORE', self.root), patch('builtins.input', return_value='4'), \
                patch.object(m, 'Mac', return_value=self.host), patch.object(m, 'interact') as interact, \
                patch.object(m.os, 'umask'), patch('builtins.print'):
            m.main()
        interact.assert_not_called()
        self.assertEqual(self.host.history, [])
        self.assertFalse((self.root/'handoff.json').exists())

    def test_exploration_menu_checks_bundle_before_handoff(self):
        m.atomic(self.root/'paths.json', b'{}')
        self.host.p = {'bundle': self.root/'bundle'}
        contract = self.host.p['bundle']/'workbench/clone/contract.json'
        contract.parent.mkdir(parents=True)
        def run_menu(version):
            m.atomic(contract, m.canonical({'operator': {'version': version}}))
            with patch.object(m, 'STORE', self.root), patch('builtins.input', side_effect=['5','TEST']), \
                    patch.object(m, 'Mac', return_value=self.host), patch.object(m.os, 'umask'), \
                    patch.object(m, 'interact') as opened:
                m.main()
                opened.assert_called_once_with(True)
        for version in ('0.3.0-preview.15', '0.3.0-preview.16', '0.3.0-preview.17', '0.3.0-preview.18'):
            with self.subTest(version=version), self.assertRaises(m.Hold):
                run_menu(version)
        self.assertFalse(self.host.history)
        run_menu(m.EXPLORER_VERSION)
        self.assertEqual(set(self.host.live), {'old'})
        self.assertTrue(m.read(self.root/'handoff.json')['explore_only'])

    def test_preview18_continuation_requires_exact_paired_build_and_never_resubmits(self):
        from scripts import continue_unlaunched
        self.assertEqual(m.CONTINUATION_SOURCE, continue_unlaunched.SOURCE)
        self.assertEqual(m.CONTINUATION_BUNDLE, continue_unlaunched.BUNDLE_SHA256)
        self.prepare_capture()
        m.atomic(self.root/'paths.json', b'{}')
        folder = self.host.p['bundle']
        contract = folder/'workbench/clone/contract.json'
        contract.parent.mkdir(parents=True)
        m.atomic(contract, m.canonical(dict(operator=dict(version='0.3.0-preview.18'))))
        source = folder/'SOURCE_COMMIT'
        source.write_text(m.CONTINUATION_SOURCE+'\n')
        for i in range(141):
            (folder/str(i)).touch()
        self.host.pins = dict(source_commit=m.CONTINUATION_SOURCE, bundle=m.inventory(folder))
        # Synthetic files have the correct version and count but no matching release digest.
        with patch.dict(m.os.environ, ATW_CAPTURE_MODE='paired-v1'), self.assertRaises(m.Hold):
            m.check_exploration_bundle(self.host)
        self.enterContext(patch.object(m, 'CONTINUATION_BUNDLE', self.host.pins['bundle']))
        for mode in ('', 'paired-v2'):
            with patch.dict(m.os.environ, ATW_CAPTURE_MODE=mode), self.assertRaises(m.Hold):
                m.check_exploration_bundle(self.host)
        with patch.dict(m.os.environ, ATW_CAPTURE_MODE='paired-v1'):
            for key in ('source_commit', 'bundle'):
                with patch.dict(self.host.pins, {key:'other'}), self.assertRaises(m.Hold):
                    m.check_exploration_bundle(self.host)
            source.write_text(m.CONTINUATION_SOURCE)
            with self.assertRaises(m.Hold):
                m.check_exploration_bundle(self.host)
            source.write_text(m.CONTINUATION_SOURCE+'\n')
            (folder/'0').write_text('changed after approval')
            with self.assertRaises(m.Hold):
                m.check_exploration_bundle(self.host)
            (folder/'0').unlink()
            with self.assertRaisesRegex(m.Hold, '数量'):
                m.check_exploration_bundle(self.host)
            (folder/'0').symlink_to(folder/'1')
            with self.assertRaisesRegex(m.Hold, '链接'):
                m.check_exploration_bundle(self.host)
            (folder/'0').unlink()
            (folder/'0').touch()
            m.check_exploration_bundle(self.host)
        self.assertFalse(self.host.history)

        self.enterContext(patch.object(m, 'STORE', self.root))
        self.enterContext(patch.object(m, 'Mac', return_value=self.host))
        self.enterContext(patch.object(m.os, 'umask'))
        self.enterContext(patch('builtins.print'))
        record = self.root/'handoff.json'
        with patch.dict(m.os.environ, ATW_CAPTURE_MODE='paired-v1'), \
                patch('builtins.input', side_effect=['5','TEST']), \
                patch.object(m, 'interact', side_effect=lambda only: setattr(self.host, 'busy', True)), \
                self.assertRaises(m.Hold):
            m.main()
        self.assertEqual(m.read(record)['phase'], 'console')
        self.assertEqual(m.read(record)['capture_mode'], 'paired-v1')
        self.host.busy = False
        with patch.dict(m.os.environ, clear=True), patch.object(m, 'interact') as opened:
            with patch('builtins.input', return_value='3'):
                m.main()
            self.assertEqual(m.read(record)['phase'], 'restored')
            self.host.scope = 'preview.17'
            with patch('builtins.input', return_value='4'):
                m.main()
            opened.assert_not_called()
        self.assertEqual(self.host.history, ['-old', '+driver', '+console', '-console', '-driver', '+old'])

    def test_old_and_new_distribution_require_exact_approved_bytes(self):
        paths = {name: self.root/name for name in m.PATHS}
        for name in ('python', 'node', 'appium', 'adb'):
            paths[name].write_bytes(b'local')
        for folder in ('bundle', 'protected', 'dependencies', 'driver_deps', 'appium_home', 'modules'):
            paths[folder].mkdir()
            (paths[folder]/'sample').write_bytes(b'ok')
        adb = paths['sdk']/'platform-tools/adb'
        adb.parent.mkdir(parents=True)
        adb.write_bytes(b'local')
        source = paths['bundle']/'SOURCE_COMMIT'
        source.write_text(m.BASE+'\n')
        legacy = m.approved_bytes(paths)
        m.verify_distribution(paths, legacy)
        source.write_text('a'*40+'\n')
        contract = paths['bundle']/'workbench/clone/contract.json'
        contract.parent.mkdir(parents=True)
        for version in ('0.3.0-preview.15', '0.3.0-preview.16', '0.3.0-preview.17', '0.3.0-preview.18'):
            with self.subTest(version=version):
                contract.write_bytes(m.canonical(dict(operator=dict(version=version))))
                m.verify_distribution(paths, dict(m.approved_bytes(paths), source_commit='a'*40))
        contract.write_bytes(m.canonical(dict(operator=dict(version=m.EXPLORER_VERSION))))
        digests = m.approved_bytes(paths)
        approved = dict(digests, source_commit='a'*40)
        m.verify_distribution(paths, approved)
        for bad in (legacy, digests, dict(approved, source_commit='b'*40),
                    dict(approved, bundle=legacy['bundle']), dict(approved, sdk_adb=''),
                    {'source_commit': 'a'*40}, dict(approved, additional_key='extra')):
            with self.assertRaises(m.Hold):
                m.verify_distribution(paths, bad)
        for altered in (paths['node'], paths['bundle']/'sample', paths['protected']/'sample', adb):
            saved = altered.read_bytes()
            altered.write_bytes(b'other')
            with self.assertRaises(m.Hold):
                m.verify_distribution(paths, approved)
            altered.write_bytes(saved)
        for bad in ('a'*39, 'A'*40, 'g'*40, 'a'*41, m.OLD, m.BASE):
            source.write_text(bad+'\n')
            with self.assertRaises(m.Hold):
                m.verify_distribution(paths, dict(m.approved_bytes(paths), source_commit=bad))
        source.write_text('a'*40+'\n')
        for prior in (m.PRIOR_EXPLORER, '0.3.0-preview.9', '0.3.0-preview.10'):
            contract.write_bytes(m.canonical(dict(operator=dict(version=prior))))
            m.verify_distribution(paths, dict(m.approved_bytes(paths), source_commit='a'*40))
            with self.assertRaises(m.Hold):
                m.verify_distribution(paths, approved)
        contract.write_bytes(m.canonical(dict(operator=dict(version='wrong'))))
        with self.assertRaises(m.Hold):
            m.verify_distribution(paths, dict(m.approved_bytes(paths), source_commit='a'*40))

    def test_exploration_requires_inactive_confirmed_matching_receipts(self):
        self.disk_baseline()
        key = 'ex-'+'a'*16
        folder = self.root/'clone-v1'/key
        folder.mkdir(parents=True)
        task = dict(key=key, status='completed', profile='explore', cleanup='confirmed')
        def api(t):
            return dict(active=None, deepseek=True, tasks=[dict({'active':False}, **t)])
        for status in ('completed', 'insufficient', 'failed', 'blocked', 'stopped'):
            row = dict(task, status=status)
            if status in ('blocked', 'stopped'):
                row['cleanup'] = 'not_created'
            m.atomic(folder/'task.json', m.canonical(row))
            m.idle_queue(self.root)
            m.drained(api(row), self.root)
        for field, value in (('key', 'bad'), ('status', 'running'), ('status', 'queued'),
                             ('active', True), ('checking', True), ('cleanup', 'unknown'),
                             ('cleanup', None), ('cleanup', 'not_created'), ('restored', False),
                             ('review_consent', True), ('deputy', {'status': 'pending'})):
            row = dict(task, **{field:value})
            m.atomic(folder/'task.json', m.canonical(row))
            with self.subTest(field=field, value=value):
                with self.assertRaises(m.Hold):
                    m.idle_queue(self.root)
                with self.assertRaises(m.Hold):
                    m.drained(api(row))
                with self.assertRaises(m.Hold):
                    m.drained(api(task), self.root)
        m.atomic(folder/'task.json', m.canonical(task))
        with self.assertRaises(m.Hold):
            m.drained(api(dict(task, status='failed')), self.root)
        m.atomic(folder/'deputy-consent.json', b'{}')
        with self.assertRaises(m.Hold):
            m.idle_queue(self.root)

    def test_foreign_driver_link(self):
        dist = self.root/'dist'
        dist.mkdir()
        (dist/'entry').symlink_to(self.root)
        with self.assertRaises(m.Hold):
            m.inventory(dist)

    def test_other_listener_and_nonloopback(self):
        for rows in (['p2', 'n*:8711'], ['p2', 'n127.0.0.1:8711', 'p3']):
            with patch.object(m, 'lsof', return_value=rows), self.assertRaises(m.Hold):
                m.listener(8711)

    def test_console_devnull(self):
        host = m.Mac.__new__(m.Mac)
        host.p = {key: self.root/key for key in m.PATHS}
        host.env, host.proc = {}, {}
        with patch.object(m.subprocess, 'Popen') as popen, patch.object(m, 'token'):
            host.spawn('console', {'log': 'unused'})
            self.assertEqual(popen.call_args.kwargs['stdout'], m.subprocess.DEVNULL)
            self.assertEqual(popen.call_args.kwargs['stderr'], m.subprocess.DEVNULL)

    def test_policy_rejection_only_before_creation(self):
        header = 'Welcome to Appium\nAppium REST http interface listener started\n--> POST /session {}\n'
        error = 'Encountered internal error running command: Error: policy_profile: unsupported capability\n'
        end = '<-- POST /session 500 failed\n'
        m.trace_idle(header+error+end)
        for invalid in (header+end, header+error, header+error+'New driver session created successfully, session aa\n'+end):
            with self.assertRaises(m.Hold):
                m.trace_idle(invalid)

    def test_invalid_terminal_needs_matching_completed_client(self):
        m.atomic(self.root/'task.json', b'{}')
        (self.root/'deputy').mkdir()
        receipt = dict(status='invalid', ended='done', exit_code=2, client_exit=0,
                       tool_calls=0, task_sha256=m.digest(b'{}'))
        m.atomic(self.root/'deputy/receipt.json', m.canonical(receipt))
        self.assertTrue(m.terminal(self.root, receipt))
        for key, value in [('client_exit', 2), ('tool_calls', 1), ('ended', ''), ('status', 'unknown'),
                           ('task_sha256', 'other')]:
            changed = dict(receipt, **{key: value})
            m.atomic(self.root/'deputy/receipt.json', m.canonical(changed))
            self.assertFalse(m.terminal(self.root, changed))

    def test_pinned_idle_module_packaged_and_checkout(self):
        source = Path(m.__file__).resolve().parents[1]/'workbench/clone/idle_evidence.py'
        data = source.read_bytes()
        self.assertEqual(m.digest(data), m.IDLE_EVIDENCE_SHA256)
        missing = self.root/'missing'
        self.assertFalse(m.no_change(missing))
        launcher = self.root/'mac_start.py'
        launcher.touch()
        local = self.root/'idle_evidence.py'
        with patch.object(m, '__file__', str(launcher)):
            with self.assertRaises(m.Hold):
                m.no_change(missing)
            local.symlink_to(source)
            with self.assertRaises(m.Hold):
                m.no_change(missing)
            local.unlink()
            local.write_bytes(data)
            self.assertFalse(m.no_change(missing))
            local.write_bytes(data+b'\n')
            with self.assertRaisesRegex(m.Hold, '未核准'):
                m.no_change(missing)

    def test_abort_verifier_has_its_own_pin_and_no_import_fallback(self):
        launcher = self.root/'mac_start.py'
        launcher.touch()
        data = b'def confirmed_abort(folder):\n    return False\n'
        local = self.root/'launch_evidence.py'
        (self.root/'idle_evidence.py').write_bytes(data)
        with patch.object(m, '__file__', str(launcher)), \
                patch.object(m, 'LAUNCH_EVIDENCE_SHA256', m.digest(data)):
            with self.assertRaises(m.Hold):
                m.launch_evidence('confirmed_abort', self.root)
            local.symlink_to(self.root/'idle_evidence.py')
            with self.assertRaises(m.Hold):
                m.launch_evidence('confirmed_abort', self.root)
            local.unlink()
            local.write_bytes(data)
            self.assertFalse(m.launch_evidence('confirmed_abort', self.root))
            local.write_bytes(data+b'\n')
            with self.assertRaisesRegex(m.Hold, '未核准'):
                m.launch_evidence('confirmed_abort', self.root)

    def test_unchanged_activation_allows_handoff_without_regrading(self):
        self.disk_baseline()
        key = 'ui-'+'7'*16
        folder = self.root/'clone-v1'/key
        (folder/'deputy').mkdir(parents=True)
        task = dict(key=key, profile='paired', origin='console', phase='first',
                    version=m.PRIOR_EXPLORER, revision='d'*40, build='b'*64,
                    status='blocked', exit_code=2, cleanup='confirmed', restored=False)
        data = m.canonical(task)
        m.atomic(folder/'task.json', data)
        receipt = dict(status='invalid', ended='done', exit_code=2, client_exit=0,
                       tool_calls=0, task_sha256=m.digest(data))
        for name in ('deputy.json', 'deputy/receipt.json'):
            m.atomic(folder/name, m.canonical(receipt))
        visible = dict(task, active=False, deputy=dict(status='invalid'), review_consent=True)
        visible.pop('version')  # Only on disk in the actual console.
        api = dict(active=None, deepseek=True, tasks=[visible])
        with patch.object(m, 'no_change', return_value=True) as proof:
            m.idle_queue(self.root)
            m.drained(api, self.root)
            self.assertEqual(proof.call_count, 2)
            self.assertEqual(proof.call_args.args, (folder,))
            self.assertEqual((folder/'task.json').read_bytes(), data)
            self.assertFalse(visible['restored'])
            self.assertEqual(visible['deputy']['status'], 'invalid')
            with self.assertRaises(m.Hold):
                m.drained(api)
            for field, bad in (('phase','replay'), ('cleanup','unknown'), ('revision','e'*40),
                               ('active',True), ('exit_code',0), ('status','verified')):
                with patch.dict(visible, {field:bad}), self.assertRaises(m.Hold):
                    m.drained(api, self.root)
            proof.return_value = False
            with self.assertRaises(m.Hold):
                m.idle_queue(self.root)
            with self.assertRaises(m.Hold):
                m.drained(api, self.root)
            proof.return_value = True
            m.atomic(folder/'deputy/receipt.json', m.canonical(dict(receipt, tool_calls=1)))
            with self.assertRaises(m.Hold):
                m.idle_queue(self.root)
            with self.assertRaises(m.Hold):
                m.drained(api, self.root)

    def test_only_prior_console_l01_candidates_load_the_extra_evidence_reader(self):
        self.disk_baseline()
        key = 'ui-'+'8'*16
        folder = self.root/'clone-v1'/key
        folder.mkdir(parents=True)
        task = dict(key=key, profile='paired', origin='console', phase='first',
                    version=m.PRIOR_EXPLORER, status='blocked', exit_code=2,
                    cleanup='confirmed', restored=False)
        with patch.object(m, 'no_change', return_value=True) as proof:
            m.atomic(folder/'task.json', m.canonical(dict(task, restored=True)))
            m.idle_queue(self.root)
            for field, bad in (('key','ui-'+'9'*16), ('cleanup','unknown'), ('restored',0),
                               ('status','verified'), ('phase','replay'), ('active',True),
                               ('origin','cli'), ('exit_code',1), ('checking',True),
                               ('profile','legacy'), ('version',m.EXPLORER_VERSION)):
                m.atomic(folder/'task.json', m.canonical(dict(task, **{field:bad})))
                with self.subTest(field=field), self.assertRaises(m.Hold):
                    m.idle_queue(self.root)
            proof.assert_not_called()

    def test_lock_blank_needs_independent_conflict(self):
        rows = ['p55', 'l']
        with patch.object(m.os, 'O_SHLOCK', 16, create=True), patch.object(m.os, 'open') as op, \
                patch.object(m.os, 'close'), patch.object(m, 'lsof', return_value=rows):
            with self.assertRaises(m.Hold):
                m.exclusive_owner(self.root/'dummy', 55, rows)
            op.side_effect = BlockingIOError
            m.exclusive_owner(self.root/'dummy', 55, rows)
            with self.assertRaises(m.Hold):
                m.exclusive_owner(self.root/'dummy', 56, rows)

    def test_log_quoted_identity(self):
        self.assertTrue(m.removal("Removing session 'abc' from our master session list", 'abc'))
        self.assertFalse(m.removal("Removing session 'abcd' from our master session list", 'abc'))

    def test_driver_relative_cli_bound_to_exact_directory(self):
        host = m.Mac.__new__(m.Mac)
        host.p = {key: self.root/key for key in m.PATHS}
        host.p['appium'] /= 'index.js'
        argv, cwd = host.command('driver', {})
        self.assertEqual(cwd/argv[1], host.p['appium'])
        self.assertEqual(argv[2:4], ['--address', '127.0.0.1'])

    def test_cwd_vnode(self):
        s = self.root.stat()
        rows = ['p99', 'D'+hex(s.st_dev), 'i'+str(s.st_ino)]
        with patch.object(m, 'lsof', return_value=rows):
            self.assertTrue(m.cwd_matches(99, self.root))
            self.assertFalse(m.cwd_matches(98, self.root))
            self.assertFalse(m.cwd_matches(99, self.root.parent))

    def test_prior_completed_client_is_inactive_even_if_current_console_rejects_it(self):
        key = 'ui-'+'b'*16
        folder = self.root/'clone-v1'/key
        private = folder/'deputy'
        private.mkdir(parents=True)
        self.disk_baseline()
        task = dict(key=key, profile='paired', status='verified', cleanup='confirmed', restored=True)
        m.atomic(folder/'task.json', m.canonical(task))
        receipt = dict(status='completed', ended='done', exit_code=0, client_exit=0, tool_calls=0,
                       task_sha256=m.digest(m.canonical(task)))
        for name, field in (('request.txt', 'input'), ('result.txt', 'output')):
            raw = name.encode('ascii')
            m.atomic(private/name, raw)
            receipt.update({field+'_sha256': m.digest(raw), field+'_bytes': len(raw)})
        for p in (private/'receipt.json', folder/'deputy.json'):
            m.atomic(p, m.canonical(receipt))
        visible = dict(task, active=False, review_consent=True, deputy=dict(status='invalid'))
        data = dict(active=None, deepseek=True, tasks=[visible])
        m.idle_queue(self.root)
        m.drained(data, self.root)
        self.assertEqual(visible['deputy']['status'], 'invalid')
        for path in (private/'result.txt', private/'request.txt', private/'receipt.json',
                     folder/'task.json'):
            saved = path.read_bytes()
            m.atomic(path, b'{}')
            with self.assertRaises(m.Hold):
                m.idle_queue(self.root)
            with self.assertRaises(m.Hold):
                m.drained(data, self.root)
            m.atomic(path, saved)

    def disk_baseline(self):
        folder = self.root/'exploration'/'enrolled'
        folder.mkdir(parents=True)
        m.atomic(folder/'task.json', m.canonical(dict(status='completed', cleanup='confirmed')))

    def test_partial_console_submission_blocks_before_handoff(self):
        self.disk_baseline()
        folder = self.root/'clone-v1'/('ui-'+'e'*16)
        folder.mkdir(parents=True)
        with self.assertRaises(m.Hold):
            m.idle_queue(self.root)
        m.atomic(folder/'submission.json', b'{}')
        with self.assertRaises(m.Hold):
            m.idle_queue(self.root)

    def test_checked_driver_exit_requires_log_before_restoring(self):
        self.flow.s = self.host.prepare()
        self.flow.s.update(previous=30, log='a'*32+'.log', driver=[300, 'gone'])
        self.flow.mark('check:driver')
        self.host.live.clear()
        with patch.object(self.host, 'check_exit', side_effect=m.Hold('missing log')):
            with self.assertRaises(m.Hold):
                self.reopen().recover()
        self.assertEqual(self.reopen().s['phase'], 'check:driver')
        self.assertFalse(self.host.history)
        self.reopen().recover()
        self.assertEqual(self.host.history, ['+old'])

    def test_failed_final_stop_guard_can_be_rechecked_before_signal(self):
        for target in ('old', 'driver', 'console'):
            host = m.Mac.__new__(m.Mac)
            with (patch.object(host, 'guard', side_effect=m.Hold('busy')),
                  patch.object(m.os, 'kill') as signal):
                with self.assertRaises(m.NotSignalled):
                    host.stop(target, {})
                signal.assert_not_called()
            real = self.host.stop
            def stop(role, state):
                if role == target:
                    raise m.NotSignalled('not sent')
                real(role, state)
            with patch.object(self.host, 'stop', side_effect=stop):
                with self.assertRaises(m.NotSignalled):
                    self.reopen().start(lambda: None)
            self.assertEqual(self.reopen().s['phase'], 'restored' if target == 'old' else target)
            self.assertIn(target, self.host.live)
            self.reopen().recover()
            self.assertEqual(set(self.host.live), {'old'})

    def test_ambiguous_stop_is_never_reissued(self):
        real = self.host.stop
        def stop(role, state):
            if role == 'console':
                raise OSError('ambiguous signal')
            real(role, state)
        with patch.object(self.host, 'stop', side_effect=stop):
            with self.assertRaises(OSError):
                self.flow.start(lambda: None)
        self.assertEqual(self.reopen().s['phase'], 'stop:console')
        with patch.object(m, 'wait_for', side_effect=m.Hold('timeout')):
            with self.assertRaises(m.Hold):
                self.reopen().recover()
        self.assertNotIn('-console', self.host.history)

    def test_restored_never_repairs_pid(self):
        host = m.Mac.__new__(m.Mac)
        host.oldpid = self.root/'service.pid'
        host.proc = {}
        m.atomic(host.oldpid, b'30\n')
        ticket = [40, 'replacement']
        state = dict(old=ticket, previous=30, phase='restored')
        with (patch.object(m, 'listener', return_value=40),
              patch.object(host, 'old', return_value=ticket),
              patch.object(host, 'ticket', return_value=ticket),
              patch.object(host, 'verify'), patch.object(host, 'shared')):
            with self.assertRaises(m.Hold):
                host.ready('old', state)
            self.assertEqual(host.oldpid.read_bytes(), b'30\n')
            state['phase'] = 'check:old'
            host.ready('old', state)
            self.assertEqual(host.oldpid.read_bytes(), b'40\n')

    def test_historical_exit_needs_associated_removal_and_events(self):
        folder = self.root/'first'
        folder.mkdir()
        marker = folder/'session.private.json'
        key = 'a'*32
        m.atomic(marker, m.canonical(dict(id=key)))
        events = m.canonical(dict(event='private_exit', rc=0, no_listener=True))
        m.atomic(self.root/'events.jsonl', events)
        m.atomic(self.root/'terminal.json', m.canonical(dict(events=m.digest(events))))
        log = self.root/'appium.log'
        text = ("Removing session '"+key+"' from our master session list\n"
                "Got response with status 200\nforward --remove\nsuccessfully closed\n")
        log.write_text(text)
        self.assertTrue(m.historical_exit(marker))
        for bad in (text.replace(key, 'b'*32), text.replace('forward --remove', ''),
                    text.replace('Got response', '--> POST /session {}\nGot response')):
            log.write_text(bad)
            self.assertFalse(m.historical_exit(marker))
        log.write_text(text)
        m.atomic(self.root/'events.jsonl', events+b'\n')
        self.assertFalse(m.historical_exit(marker))

    def incident(self):
        self.disk_baseline()
        folder = self.root/'clone-v1'/('ui-'+'f'*16)
        (folder/'first').mkdir(parents=True)
        task = dict(key=folder.name, profile='paired', origin='console', phase='first',
                    version='0.3.0-preview.11', revision='88ffb4c966d4dd74434ba780b6c2637451dfd1b0',
                    build='b'*64, status='blocked', exit_code=2, restored=False, cleanup='unknown')
        m.atomic(folder/'task.json', m.canonical(task))
        marker = folder/'first/session.private.json'
        m.atomic(marker, m.canonical(dict(id='a'*32, at='then')))
        return folder, task, marker

    def abort_incident(self):
        folder = self.root/'clone-v1'/('ex-'+'2'*16)
        folder.mkdir(parents=True)
        task = dict(key=folder.name, id=folder.name, profile='explore', origin='console', phase='受阻',
                    revision='a'*40, build='b'*64, capture_mode='paired-v1', package='org.example.app',
                    status='blocked', exit_code=2, worker_exit=1, cleanup='unknown', restored=True)
        marker = folder/'session.private.json'
        m.atomic(folder/'task.json', m.canonical(task))
        m.atomic(marker, m.canonical({'creating':'then'}))
        return folder, task, marker

    def test_abort_requires_independent_disk_review_in_both_console_versions(self):
        self.disk_baseline()
        folder, task, marker = self.abort_incident()
        visible = dict(task, active=False, checking=False, review_consent=False, deputy={})
        for key in ('id', 'worker_exit'):
            del visible[key]
        data = dict(active=None, tasks=[visible], deepseek=False, explore_only=True, capture_mode='paired-v1')
        def drain():
            m.drained(data, self.root, explore_only=True, capture_mode='paired-v1')
        for extra in ({}, {'confirmed_abort':True}):
            visible.update(extra)
            for answer in (None, False, 1):
                with patch.object(m, 'launch_evidence', return_value=answer):
                    with self.assertRaises(m.Hold):
                        m.idle_queue(self.root)
                    with self.assertRaises(m.Hold):
                        drain()
            with patch.object(m, 'launch_evidence', return_value=True) as proof:
                m.idle_queue(self.root)
                drain()
                proof.assert_called_with('confirmed_abort', folder)
        with patch.object(m, 'launch_evidence', side_effect=[True, False]), self.assertRaises(m.Hold):
            m.idle_queue(self.root)
        with patch.object(m, 'launch_evidence', return_value=True):
            for key, value in [('active',True), ('checking',True), ('confirmed_abort',False),
                               ('revision','c'*40), ('build','d'*64), ('capture_mode','other'),
                               ('package','org.example.other'), ('restored',False), ('origin','cli')]:
                with self.subTest(key=key), patch.dict(visible, {key:value}), self.assertRaises(m.Hold):
                    drain()
            del visible['revision'], visible['capture_mode']
            drain()  # An older projection can omit both. The source is still the original on disk.
            with self.assertRaises(m.Hold):
                m.drained(data, explore_only=True, capture_mode='paired-v1')
            self.assertEqual(m.read(folder/'task.json'), task)
            self.assertEqual(m.read(marker), {'creating':'then'})
            for key, value in [('status','failed'), ('restored',False), ('origin','cli'),
                               ('capture_mode',None), ('id','bad'), ('exit_code',0), ('checking',True)]:
                m.atomic(folder/'task.json', m.canonical(dict(task, **{key:value})))
                with self.subTest(key=key), self.assertRaises(m.Hold):
                    m.idle_queue(self.root)
            m.atomic(folder/'task.json', m.canonical(task))
            for invalid in ({}, {'id':'abc'}, {'creating':'then','closed':True}):
                m.atomic(marker, m.canonical(invalid))
                with self.assertRaises(m.Hold):
                    m.idle_queue(self.root)
            m.atomic(marker, m.canonical({'creating':'then'}))
            (folder/'first').mkdir()
            m.atomic(folder/'first/session.private.json', marker.read_bytes())
            with self.assertRaises(m.Hold):
                m.idle_queue(self.root)

    def test_abort_only_excludes_the_exact_failed_creation_after_a_closed_probe(self):
        previous, _, _ = self.incident()
        folder, _, _ = self.abort_incident()
        host = m.Mac.__new__(m.Mac)
        host.p = dict(root=self.root, log=self.root/('c'*32+'.log'))
        path = self.root/('b'*32+'.log')
        header = (b'Welcome to Appium\n' + m.DRIVER_READY.encode() +
                  b'\nAppium REST http interface listener started\n')
        probe = (b'--> POST /session -\nNew driver session created successfully, session aa\n'
                 b'<-- POST /session 200 -\n--> DELETE /session/aa -\n'
                 b'Removing session aa from session list\n<-- DELETE /session/aa 200 -\n')
        failed = b'--> POST /session -\n<-- POST /session 500 -\n'
        raw = header + probe + failed
        def prior(name, candidate, *args):
            self.assertEqual(candidate, previous)
            if name == 'reconciled':
                return True
            self.assertEqual(name, 'reviewed_prefix')
            return None
        def verifier(name, *args):
            if name == 'confirmed_abort':
                return args == (folder,)
            self.assertEqual(name, 'reviewed_abort')
            root, log, source = args
            self.assertEqual(root, self.root)
            return result if log == path and source == raw else None
        with patch.object(m, 'STORE', self.root), patch.object(m, 'evidence', side_effect=prior), \
                patch.object(m, 'launch_evidence', side_effect=verifier):
            self.assertEqual(m.idle_queue(self.root), previous)
            result = header + probe
            self.assertEqual(host.driver_trace(path, raw), raw.decode())
            with self.assertRaises(m.Hold):
                m.trace_idle(raw.decode())
            with self.assertRaises(m.Hold):
                host.driver_trace(self.root/('d'*32+'.log'), raw)
            for result in (None, True, b'', header, header + probe + b'\n'):
                with self.assertRaises(m.Hold):
                    host.driver_trace(path, raw)
            for raw in (header + probe + failed*2, header + probe + failed + b'--> POST /session -\n',
                        header + probe.replace(b'Removing session aa', b'Removing session bb') + failed,
                        header + probe + failed + b'partial', header + probe + failed + b'ATW_CAPTURE_AUDIT_INVALID\n'):
                result = raw.replace(failed, b'', 1)
                with self.assertRaises(m.Hold):
                    host.driver_trace(path, raw)

    def test_review_is_required_and_read_only(self):
        folder, task, marker = self.incident()
        original = marker.read_bytes()
        visible = dict(task, active=False, deputy={}, review_consent=False)
        visible.pop('version')
        api = dict(active=None, deepseek=True, tasks=[visible])
        for call in (lambda: m.idle_queue(self.root), lambda: m.drained(api, self.root)):
            with self.assertRaises(m.Hold):
                call()  # unreviewed checkout, including a missing verifier
            for answer in (None, False, 1):
                with patch.object(m, 'evidence', return_value=answer), self.assertRaises(m.Hold):
                    call()
            with patch.object(m, 'evidence', return_value=True) as proof:
                call()
                proof.assert_called_with('reconciled', folder)
        self.assertEqual(marker.read_bytes(), original)
        self.assertEqual((folder/'task.json').read_bytes(), m.canonical(task))
        with patch.object(m, 'evidence', return_value=True):
            for k, v in (('revision', '0'*40), ('version', m.PRIOR_EXPLORER), ('origin', 'other'),
                         ('phase', 'replay'), ('active', True), ('checking', True),
                         ('cleanup', 'confirmed'), ('status', 'failed'), ('restored', True)):
                m.atomic(folder/'task.json', m.canonical(dict(task, **{k:v})))
                with self.assertRaises(m.Hold):
                    m.idle_queue(self.root)
            m.atomic(folder/'task.json', m.canonical(task))
            visible.update(build='c'*64)
            with self.assertRaises(m.Hold):
                m.drained(api, self.root)
            m.atomic(folder/'session.private.json', b'{}')
            with self.assertRaises(m.Hold):
                m.idle_queue(self.root)

    def test_only_reviewed_dedicated_prefix_can_end_unknown_exit(self):
        folder, _, _ = self.incident()
        host = m.Mac.__new__(m.Mac)
        host.p = dict(root=self.root, log=self.root/('c'*32+'.log'))
        path = self.root/('b'*32+'.log')
        state = dict(log=path.name)
        header = b'Welcome to Appium\nAppium REST http interface listener started\n'
        prefix = (header + b'--> POST /session {}\nNew driver session created successfully, session aa\n'
                  b'<-- POST /session 200 OK\n--> DELETE /session/aa {}\nRemoving session aa from session list\n')
        from test_reconciliation import STATUS
        from workbench.clone import idle_evidence
        def verify(name, candidate, *args):
            if name == '_check_tail':
                try:
                    return idle_evidence._check_tail(candidate)
                except ValueError:
                    raise m.Hold('bad tail')
            self.assertEqual(candidate, folder)
            if name == 'reconciled':
                return True
            self.assertEqual(name, 'reviewed_prefix')
            actual, raw = args
            if actual != path:
                return None
            m.check(raw.startswith(prefix), 'prefix changed')
            return offset

        with patch.object(m, 'STORE', self.root), patch.object(m, 'evidence', side_effect=verify):
            offset = len(prefix)
            m.atomic(path, prefix+STATUS)
            host.check_exit(state)
            # Synthetic macOS file and process identity. No real lsof or token calls.
            from types import SimpleNamespace
            actual_regular = m.regular
            def metadata(file, private=False):
                info = actual_regular(file, private)
                if file != path:
                    return info
                fields = ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns', 'st_ctime_ns')
                return SimpleNamespace(st_birthtime=0, **{k:getattr(info, k) for k in fields})
            with patch.object(m, 'regular', side_effect=metadata), patch.object(
                    m, 'lsof', return_value=['p42', 'n'+str(path)]) as log_owner, patch.object(
                    m, 'token', return_value=[42, '00'*8]):
                self.assertEqual(host.log_idle(42, path, dedicated=True), path.read_text())
                with self.assertRaises(m.Hold):
                    host.log_idle(42, path)
                log_owner.return_value = []
                with self.assertRaises(m.Hold):
                    host.log_idle(42, path, dedicated=True)
            other = self.root/('d'*32+'.log')
            host.driver_trace(other, header)
            for target in (other, host.p['log']):
                with self.assertRaises(m.Hold):
                    host.driver_trace(target, prefix)
            for bad in (header, prefix[:-1], prefix.replace(b'aa', b'bb'), prefix+prefix,
                        prefix+b'--> POST /session {}\n', prefix+b'<-- DELETE /session/aa 200 OK\n',
                        prefix+b'--> GET /session/aa {}\n', prefix+b'--> POST /other {}\n',
                        prefix+b'--> GET /status {}\n', prefix+b'partial'):
                m.atomic(path, bad)
                with self.assertRaises(m.Hold):
                    host.check_exit(state)
            m.atomic(path, prefix)
            for offset in (None, True, 0, -1, len(prefix)-1, len(prefix)+1):
                with self.assertRaises(m.Hold):
                    host.check_exit(state)
