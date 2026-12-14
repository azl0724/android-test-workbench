"""One host selection on an already running server. Never request a guest service."""
import hashlib
from contextlib import closing,contextmanager
import os
import re
import select
import socket
import struct
import subprocess
import time

from .guest_baseline import GuestBaselineError, _recv, _remaining
from .mac_guest_preflight import _peer
from .qt_adb_release import official_qt_adb
from .recovery_listener import _listener


def measured(stage,part,fn,*args):
    from .component_journal import _Trace
    if isinstance(stage,_Trace):return stage.measured(part,fn,*args)
    return fn(*args)


def _exchange(sock, serial, guard, deadline, stage, *, commit=None):
    request = ('host:tport:serial:' + serial).encode('ascii')
    stage('before_send')
    guard()
    stage('sending')
    if commit is not None:
        commit()
    sock.settimeout(_remaining(deadline))
    sock.sendall(f'{len(request):04x}'.encode('ascii') + request)
    stage('awaiting_reply')
    status = _recv(sock, 4, deadline)
    if status == b'FAIL':
        length = _recv(sock, 4, deadline)
        if not re.fullmatch(b'[0-9A-Fa-f]{4}', length) or int(length, 16) > 1024:
            raise GuestBaselineError('guest_selection_invalid_failure')
        reason = _recv(sock, int(length, 16), deadline)
        result = {'reply':'FAIL','private_reason':reason.decode('ascii','backslashreplace')}
    elif status == b'OKAY':
        tid, = struct.unpack('=Q', _recv(sock, 8, deadline))
        if not tid:
            raise GuestBaselineError('guest_selection_invalid_id')
        result = {'reply':'OKAY','transport_id':tid}
    else:
        raise GuestBaselineError('guest_selection_invalid_reply')
    stage('verifying_reply')
    guard()
    _remaining(deadline)
    return result


def observe(serial, resource, lock_stable):
    if (not isinstance(serial,str) or not re.fullmatch(r'[A-Za-z0-9_.:\[\]-]{1,512}',serial)
            or hashlib.sha256(serial.encode()).hexdigest()!=resource):
        raise GuestBaselineError('guest_selection_resource_mismatch')
    trace = {'stage':'verifying_image'}
    try:
        return _observe(serial, lock_stable, lambda name:trace.update(stage=name))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        # The recovery report is private. Never export this as an authorization.
        return dict(trace,reply='unverified',error_type=type(exc).__name__,private_error=str(exc))


def _listener_sample(deadline):
    status,listener=_listener(deadline)
    if status=='timeout':raise GuestBaselineError('guest_read_deadline')
    return status,listener


def _observe(serial, lock_stable, stage):
    deadline = time.monotonic() + 10
    with retained_selection(serial,lock_stable,stage,deadline) as (_,reply,_guard,_owner):
        return reply


@contextmanager
def retained_selection(serial,lock_stable,stage,deadline):
    from contextlib import ExitStack
    with ExitStack() as stack:
        _remaining(deadline)
        binary,image_stable=measured(stage,'image',stack.enter_context,official_qt_adb(deadline))
        _remaining(deadline)
        identity = os.fstat(binary.fileno())
        stage('checking_listener')
        _remaining(deadline)
        status, listener = measured(stage,'listener',_listener_sample,deadline)
        if status != 'loopback_visible':
            raise GuestBaselineError('guest_selection_listener_unverified')
        lock_stable()
        stage('watching_owner')
        with closing(select.kqueue()) as events:
            events.control([select.kevent(listener[0], filter=select.KQ_FILTER_PROC,
                flags=select.KQ_EV_ADD, fflags=select.KQ_NOTE_EXEC|select.KQ_NOTE_EXIT)],0,0)
            stage('opening_loopback')
            with socket.create_connection(('127.0.0.1',5037),_remaining(deadline)) as sock:
                def owner(call_end=deadline):
                    until=min(deadline,call_end)
                    _remaining(until)
                    lock_stable()
                    image_stable()
                    if (measured(stage,'listener',_listener_sample,until)!=('loopback_visible',listener)
                            or events.control(None,1,0)):
                        raise GuestBaselineError('guest_selection_peer_changed')
                    _remaining(until)
                def guard(call_end=deadline):
                    until=min(deadline,call_end)
                    _remaining(until)
                    if measured(stage,'peer',_peer,sock,identity,until)!=listener[0]:
                        raise GuestBaselineError('guest_selection_peer_changed')
                    owner(until)
                # Listener/image verification can block. Revalidate the original
                # recovery lock and approval after it, not just on entry.
                reply=_exchange(sock,serial,guard,deadline,stage,commit=lock_stable)
                yield sock,reply,guard,owner
