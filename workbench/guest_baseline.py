"""Bounded read-only ADB smart-socket client for the three helper packages.

The resource owner supplies fresh connected sockets to its authenticated ADB
server and its selected transport ID under this lease. This module does not
discover servers, pair devices, start adb or accept a transport from JSON.
"""
import hashlib
import re
import struct
import time

from .helper_admission import PACKAGES


class GuestBaselineError(ValueError):
    pass


def _remaining(deadline):
    left = deadline - time.monotonic()
    if not left > 0:
        raise GuestBaselineError('guest_read_deadline')
    return left


def _recv(sock, n, deadline):
    result = bytearray()
    while len(result) < n:
        sock.settimeout(_remaining(deadline))
        chunk = sock.recv(n-len(result))
        if not chunk:
            raise GuestBaselineError('guest_protocol_truncated')
        result.extend(chunk)
    return bytes(result)


def _service(sock, name, deadline):
    raw = name.encode('ascii')
    sock.settimeout(_remaining(deadline))
    sock.sendall(f'{len(raw):04x}'.encode('ascii') + raw)
    if _recv(sock, 4, deadline) != b'OKAY':
        raise GuestBaselineError('guest_service_unavailable')


def _query(open_socket, transport, command, deadline, active):
    with open_socket(_remaining(deadline)) as sock:
        active()
        _service(sock, 'host:transport-id:'+str(transport), deadline)
        active()
        _service(sock, 'shell,v2,raw:'+command, deadline)
        out = bytearray()
        for _ in range(64):
            kind, size = struct.unpack('<BI', _recv(sock, 5, deadline))
            if size > 4096-len(out):
                raise GuestBaselineError('guest_output_limit')
            payload = _recv(sock, size, deadline)
            if kind == 1:
                out.extend(payload)
            elif kind == 2 and not payload:
                continue
            elif kind == 3 and size == 1:
                return payload[0], bytes(out).strip()
            else:
                raise GuestBaselineError('guest_read_unconfirmed')
        raise GuestBaselineError('guest_frame_limit')


class LockedGuestBaseline:
    """Read only snapshots, never an admission/idle/terminal receipt."""
    def __init__(self, lease, serial, transport_id, open_socket):
        if (type(transport_id) is not int or transport_id <= 0 or not callable(open_socket)
                or lease.key != hashlib.sha256(serial.encode()).hexdigest()):
            raise GuestBaselineError('guest_transport_binding')
        self.lease, self.key = lease, lease.verification_key
        self.transport, self.open_socket = transport_id, open_socket
        self.used = False
        self._active()

    def _active(self):
        if not self.key or not self.lease.acquired or self.lease.finished or self.lease.verification_key != self.key:
            raise GuestBaselineError('guest_lease_changed')

    def read(self, deadline):
        if self.used:
            raise GuestBaselineError('guest_baseline_consumed')
        self.used = True
        def read(command):
            self._active()
            answer = _query(self.open_socket, self.transport, command, deadline, self._active)
            self._active()
            _remaining(deadline)
            return answer
        code, listing = read('pm list instrumentation '+PACKAGES[0])
        runner = (f'instrumentation:{PACKAGES[1]}/androidx.test.runner.AndroidJUnitRunner '
                  f'(target={PACKAGES[0]})').encode('ascii')
        if code != 0 or listing != runner:
            raise GuestBaselineError('guest_runner_unconfirmed')
        result = {}
        for package in PACKAGES:
            code, out = read('pidof '+package)
            if code == 1 and not out:
                result[package] = 'no_pid_reported'
            elif code == 0 and re.fullmatch(rb'[1-9][0-9]*(?: [1-9][0-9]*)*',out):
                result[package] = 'present_owner_unknown'
            else:
                raise GuestBaselineError('guest_pid_query_unconfirmed')
        return result
