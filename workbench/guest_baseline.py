"""Bounded read-only ADB smart-socket client for the three helper packages.

The resource owner supplies fresh connected sockets to its authenticated ADB
server and its selected transport ID under this lease. This module does not
discover servers, pair devices, start adb or accept a transport from JSON.
"""
import hashlib
import re
import struct
import time
import threading
from contextlib import contextmanager, nullcontext
from typing import NamedTuple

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


class ClaimTicket(NamedTuple):
    key: str
    verification_key: str


def bounded_claim(broker, lease, deadline):
    """Broker may only resolve a non-owning socket factory. A late response
    has no reference to the live lease and cannot dispatch a guest request."""
    ticket=ClaimTicket(lease.key,lease.verification_key)
    ready=threading.Event()
    result=[]
    def resolve():
        try:
            _remaining(deadline)
            result.append(broker.claim(ticket,deadline))
        except Exception:
            pass
        finally:
            ready.set()
    _remaining(deadline)
    threading.Thread(target=resolve,daemon=True).start()
    ready.wait(_remaining(deadline))
    _remaining(deadline)
    if not result:raise GuestBaselineError('guest_claim_unavailable')
    return result[0]


class ServiceGeneration:
    """One broker-owned service lifetime. Never reactivate after revoke."""
    def __init__(self):
        self._lock=threading.Lock()
        self._revoked=threading.Event()

    def attach_sender(self,live,end):
        if not self._lock.acquire(timeout=_remaining(end)):
            raise GuestBaselineError('guest_read_deadline')
        try:
            if hasattr(self,'_sender'):
                raise GuestBaselineError('guest_service_changed')
            self._sender=live
            self.check_live()
            _remaining(end)
        finally:self._lock.release()

    def revoke(self):
        with self._lock:
            self._revoked.set()

    def revoke_until(self,deadline):
        # A timeout defers only the drain, never reopens send admission.
        self._revoked.set()
        left=deadline-time.monotonic()
        if not (0<left<=threading.TIMEOUT_MAX and self._lock.acquire(timeout=left)):
            return False
        try:
            return time.monotonic()<deadline
        finally:
            self._lock.release()

    def check_live(self):
        # A pending drain sets the stop bit even while a sender owns the lock.
        if self._revoked.is_set():
            raise GuestBaselineError('guest_service_changed')
        if hasattr(self,'_sender'):
            try:self._sender()
            except BaseException:
                self._revoked.set()
                raise

    @contextmanager
    def sending(self,deadline):
        if not self._lock.acquire(timeout=_remaining(deadline)):
            raise GuestBaselineError('guest_read_deadline')
        try:
            self.check_live()
            yield
        finally:self._lock.release()


def wire_guard(lease,key,extra=None,*,generation=None,final=None,permission=None):
    def send(sock,frame,deadline):
        sock.setblocking(False)
        lock=lease._verification_lock  # same serialization as release/finish
        if not lock.acquire(timeout=_remaining(deadline)):
            raise GuestBaselineError('guest_read_deadline')
        try:
            if extra:extra()
            if not key or not lease.acquired or lease.finished or key!=lease.verification_key:
                raise GuestBaselineError('guest_lease_changed')
            with ((generation.sending(deadline) if generation is not None else nullcontext()),
                  (permission(deadline) if permission is not None else nullcontext()) as recheck):
                if final:final()
                if generation is not None:generation.check_live()
                if recheck is not None:recheck()
                if not lease.acquired or lease.finished or key!=lease.verification_key:
                    raise GuestBaselineError('guest_lease_changed')
                _remaining(deadline)
                if sock.send(frame)!=len(frame):
                    raise GuestBaselineError('guest_short_write')
        finally:lock.release()
    return send


def _service(sock, name, deadline, guard):
    raw = name.encode('ascii')
    guard(sock,f'{len(raw):04x}'.encode('ascii')+raw,deadline)
    if _recv(sock, 4, deadline) != b'OKAY':
        raise GuestBaselineError('guest_service_unavailable')


def _query(open_socket, serial, transport, command, deadline, guard):
    with open_socket(_remaining(deadline)) as sock:
        _service(sock,'host:tport:serial:'+serial,deadline,guard)
        if struct.unpack('=Q',_recv(sock,8,deadline))[0]!=transport:
            raise GuestBaselineError('guest_transport_binding')
        _service(sock, 'shell,v2,raw:'+command, deadline,guard)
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
    def __init__(self, lease, serial, transport_id, open_socket, live=None,*,generation,final=None):
        if (type(transport_id) is not int or transport_id <= 0 or not callable(open_socket)
                or lease.key != hashlib.sha256(serial.encode()).hexdigest()):
            raise GuestBaselineError('guest_transport_binding')
        self.lease, self.key = lease, lease.verification_key
        self.serial=serial
        if type(generation) is not ServiceGeneration:
            raise GuestBaselineError('guest_generation_required')
        self.guard=wire_guard(lease,self.key,live,generation=generation,final=final)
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
            answer = _query(self.open_socket,self.serial,self.transport,command,deadline,self.guard)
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
