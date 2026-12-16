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

    def prepare(self):
        return dict(scope=self.scope, old=self.live['old'], alias='sample')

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
                 'Removing session aabb from list\n<-- DELETE /session/aabb 200 OK\n')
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
