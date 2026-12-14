"""Offline parser / fixed command / original-lock checks. No ADB or approval."""
import io
import hashlib
import json
import socket
import sys
from contextlib import nullcontext
from pathlib import Path
import struct
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from workbench import helper_install_read as read
from workbench.device_lease import DeviceLease, LeaseBlocked


def expected():
    rows = [[name, str(i)*64, 'a'*64] for i, name in enumerate(read._NAMES)]
    settings = read._BUILDS[2]
    rows[2][1:] = [settings.sha256, settings.artifact_signer]
    return rows


def body(values):
    return ''.join(f'{p} {v}\n' for p, v in zip(read._NAMES, values)).encode()


class Reply(io.BytesIO):
    def settimeout(self, timeout):
        pass

    recv = io.BytesIO.read


def frame(kind, payload):
    return struct.pack('<BI', kind, len(payload)) + payload


class InstallRead(unittest.TestCase):
    def test_terminal_is_one_pending_write_between_checks(self):
        now = [4.0]
        checks = []
        receipt = dict(status='pending', candidate_sha256='a'*64)
        def check():
            checks.append('guard')
        def write(fd, data):
            checks.append('write')
            self.assertEqual(json.loads(data), receipt)
            return len(data)
        with patch.object(read.sys, 'stdout', Mock(fileno=lambda: 1)), \
                patch.object(read.select, 'select', return_value=([], [1], [])) as ready, \
                patch.object(read.os, 'write', side_effect=write) as emit, \
                patch.object(read.time, 'monotonic', side_effect=lambda: now[0]):
            read._terminal(receipt, 4.25, check)
            ready.assert_called_once_with([], [1], [], 0.25)
            self.assertEqual(checks, ['guard','guard','write','guard'])
            def late(fd, data):
                now[0] = 4.25
                return len(data)
            for fault in (late, lambda fd, data: len(data)-1, BrokenPipeError()):
                now[0] = 4.0
                emit.reset_mock()
                emit.side_effect = fault
                with self.assertRaises((OSError, ValueError)):
                    read._terminal(receipt, 4.25, check)
                emit.assert_called_once()
            emit.reset_mock()
            def spent(*args):
                now[0] = 4.25
                return [], [1], []
            ready.side_effect = spent
            with self.assertRaisesRegex(ValueError, 'deadline'):
                read._terminal(receipt, 4.25, check)
            emit.assert_not_called()

    def test_denied_presence_no_query_or_fallback(self):
        serial = 'fixture'
        key = hashlib.sha256(serial.encode()).hexdigest()
        native = Mock()
        native.console_session.return_value = 7
        native.perform_install_read.side_effect = ValueError('attended_not_authorized')
        saves = []
        left, right = socket.socketpair()
        selection = (left, dict(reply='OKAY', transport_id=8), lambda: None, lambda: None)
        with left, right, patch.dict(sys.modules, {'workbench._mac_attended': native}), \
                patch('workbench._mac_attended', native, create=True), \
                patch('workbench.component_commit.retained_selection',
                      return_value=nullcontext(selection)) as retained:
            result = read.observe_and_publish(serial, key, lambda: None,
                lambda record, check: saves.append(record), install_read=True)
            self.assertEqual([result], saves)
            self.assertEqual('attended_not_authorized', result['reason'])
            self.assertEqual('not_sent', result['send_phase'])
            retained.assert_called_once()
            native.perform_install_read.assert_called_once()
            native.perform_component.assert_not_called()
            right.settimeout(1)
            self.assertEqual(b'', right.recv(1))  # cancellation disposed the socket

    def test_fixed_script_absence_and_uncertainty(self):
        # Only shell functions, no device tools or real files. Never call a
        # package outside the four, and require explicit user 0 every time.
        functions = r"""
am(){ [ "$*" = get-current-user ] && echo "$USER_FIXTURE"; }
cmd(){
    case "$*" in
        "package path --user 0 "*) return 1 ;;
        "package list packages --user 0 -U "*) ;;
        *) return 77 ;;
    esac
    case "$MODE" in
        failed) return 1 ;;
        retained) case "$*" in *" -u "*) echo "package:$7 uid:10001";; esac ;;
        malformed) echo broken ;;
        sibling) [ "$6" != io.appium.uiautomator2.server ] ||
                  echo "package:io.appium.uiautomator2.server.test uid:10002" ;;
    esac
    return 0
}
"""
        for mode in ('empty', 'failed', 'retained', 'malformed', 'sibling', 'wrong_user'):
            proc = subprocess.run(['/bin/bash', '-c', functions + read._SCRIPT],
                env={'PATH': '/usr/bin:/bin', 'MODE': mode,
                     'USER_FIXTURE': '1' if mode == 'wrong_user' else '0'},
                capture_output=True, timeout=5)
            if mode == 'wrong_user':
                self.assertEqual((51, b''), (proc.returncode, proc.stdout))
            else:
                self.assertEqual((0, b''), (proc.returncode, proc.stderr))
                state = 'absent' if mode in ('empty', 'sibling') else 'unknown'
                self.assertEqual(body([state]*4), proc.stdout, mode)

    def test_current_and_stock_are_distinct_from_unknown(self):
        rows = expected()
        samples = read._parse(body([f'{10000+i} {r[1]}' for i, r in enumerate(rows)]))
        results = read.compare(samples, rows)
        self.assertEqual(['installed_match']*4, [v['comparison'] for v in results.values()])
        self.assertNotEqual(results[rows[2][0]]['signer_from_pinned_bytes'], rows[0][2])
        mixed = body(['10000 '+read._BUILDS[0].sha256, 'absent', '10002 '+'b'*64, 'unknown'])
        result = read.compare(read._parse(mixed), rows)
        self.assertEqual(['signer_incompatible','absent_user0','unverified','unverified'],
                         [v['comparison'] for v in result.values()])
        self.assertIsNone(result[rows[2][0]]['signer_from_pinned_bytes'])
        samples[rows[1][0]]['uid'] = 10000
        self.assertEqual(['unverified']*2, [v['comparison'] for v in
                         read.compare(samples, rows).values()][:2])
        rows[2][2] = rows[0][2]
        with self.assertRaises(ValueError):
            read.compare(samples, rows)

    def test_exact_frame_and_exit(self):
        raw = body(['absent']*4)
        good = b'OKAY' + frame(1, raw)
        end = frame(3, b'\0')
        self.assertEqual(read._parse(raw), read._read(Reply(good+end), time.monotonic()+2))
        for wire in (good, good+end[:-1], good+end+b'x', good+frame(3,b'\1'),
                     good+frame(2,b'warning')+end, b'FAIL'):
            with self.assertRaises(ValueError):
                read._read(Reply(wire), time.monotonic()+2)
        for bad in (raw[:-1], raw+raw, raw.replace(b'absent', b''),
                    raw.replace(b'absent', b'110000 '+b'a'*64),
                    raw.replace(b'.test ', b' ')):
            with self.assertRaises(ValueError):
                read._parse(bad)

    def test_original_quarantine_not_consumed(self):
        with tempfile.TemporaryDirectory() as folder:
            lease = DeviceLease('fixture', Path(folder))
            state = lease.directory/(lease.key+'.state')
            raw = (json.dumps(dict(schema='device-lease/1',status='active'))+'\n').encode()
            for path, data in ((state, raw), (state.with_suffix('.lock'), b'')):
                read.op._publish(path, data)
            with read._locked_original(lease) as (_, _, check, *_):
                check()
                with self.assertRaises(LeaseBlocked):
                    with read._locked_original(lease):
                        self.fail('second lease')
                check()
            self.assertEqual(raw, state.read_bytes())
