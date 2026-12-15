"""Mac foreground ADB owner. No discovery; default deny outbound.

This is NOT a grant for an external listener, an Appium endpoint, or a way to
turn a guest preflight into a session. The listener is always inherited;
only a redeemed operator-once transfer can scope a single outgoing peer.
"""
import hashlib
import tempfile
import ipaddress
import threading
from dataclasses import dataclass
import os
from pathlib import Path
import platform
import pwd
import re
import select
import socket
import stat
import struct
import subprocess
import sys
from contextlib import contextmanager, ExitStack

from .guest_baseline import ServiceGeneration, _remaining, _recv, _service, wire_guard
from .mac_guest_preflight import _peer, _platform_pin, _verify_platform, check
from .sealed_listener import SealedListener

_ADB = '8f2fa7dbc3f4e09f5610874b419cfaafa8d8bb91cde80a75df2f2325335c8899'
# Additional child-only restrictions, including no key creation or update.
_POLICY = '(version 1)(allow default)(deny network-outbound)(deny network-bind)(deny file-write*)'


@dataclass(frozen=True, slots=True)
class _Endpoint:
    version: object
    selection: object
    measurement: object
    generation: ServiceGeneration
    address: tuple
    sealed: bool = False
    initial: object = None

    def __call__(self):
        return self.version()


def _canonical_target(serial):
    # A smart-socket request, not a TCP retry guarantee or hardware identity.
    # Only a canonical numeric endpoint is admissible; no resolver fallback.
    address, sep, port = serial.rpartition(':')
    check(sep and re.fullmatch('[1-9][0-9]{0,4}',port) and int(port)<=65535
          and re.fullmatch('[0-9.]+',address), 'owned_adb_target')
    try:
        ip = ipaddress.IPv4Address(address)
    except ValueError:
        raise ValueError('owned_adb_target') from None
    check(str(ip)==address and not (ip.is_multicast or ip.is_unspecified or ip.is_loopback
          or ip.is_reserved or ip.is_link_local),'owned_adb_target')
    return serial


def review_outbound_policy(serial, resource):
    """Canonical single peer. Not authority to launch or select it."""
    target=_canonical_target(serial)
    check(hashlib.sha256(target.encode('ascii')).hexdigest()==resource,'owned_adb_target')
    return _POLICY+'(allow network-outbound (remote ip "'+target+'"))'


def _connect_once(sock, serial, guard, deadline):
    _canonical_target(serial)
    _service(sock,'host:connect:'+serial,deadline,guard)
    size=_recv(sock,4,deadline)
    expected=('connected to '+serial).encode('ascii')
    check(re.fullmatch(b'[0-9a-fA-F]{4}',size) and int(size,16)==len(expected)
          and _recv(sock,len(expected),deadline)==expected,'owned_adb_connect_unconfirmed')
    sock.settimeout(_remaining(deadline))
    check(sock.recv(1)==b'', 'owned_adb_connect_unconfirmed')
    _remaining(deadline)


def _platform_before(root):
    from .driver_runtime import _hash_checkpoint
    pin=_platform_pin()
    _hash_checkpoint()
    _verify_platform(root,pin)


def _adb_image(binary):
    from .driver_runtime import _stream_digest
    # Worker owns its descriptor even when the waiting owner times out.
    with binary.open('rb') as stream:
        image=os.fstat(stream.fileno())
        check(_stream_digest(stream)==_ADB,'owned_adb_image')
        return image


@contextmanager
def host_owner(lease, platform_tools, deadline, *, sealed=False, operator=None, startup_end=None):
    """Offer bounded host operations on the pinned child's listener only."""
    start=deadline if startup_end is None else min(deadline,startup_end)
    _remaining(start)
    check(sys.platform == 'darwin' and platform.machine() == 'arm64', 'owned_adb_platform')
    key = lease.verification_key
    running = False
    def active():
        check(key and lease.acquired and not lease.finished and lease.verification_key == key,
              'guest_lease_changed')
        _remaining(deadline if running else start)
    active()
    root = Path(platform_tools).resolve(strict=True)
    _remaining(start)
    binary = root / 'adb'
    from .driver_runtime import _verify_before
    _verify_before(start,_platform_before,root)
    _remaining(start)
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    _remaining(start)
    identity = (home / '.android' / 'adbkey').lstat()
    check(stat.S_ISREG(identity.st_mode) and identity.st_uid == os.getuid()
          and not identity.st_mode & 0o077 and identity.st_nlink == 1, 'owned_adb_identity')
    _remaining(start)
    with binary.open('rb') as exe, ExitStack() as stack:
        image = os.fstat(exe.fileno())
        check(os.path.samestat(image,_verify_before(start,_adb_image,binary)), 'owned_adb_image')
        _remaining(start)
        pool = SealedListener() if sealed else None
        if pool:
            try:
                listener = stack.enter_context(pool.prepared(start))
            except (ImportError, OSError):
                raise ValueError('owned_adb_pool_unavailable') from None
            address = pool.address
        else:
            listener = stack.enter_context(socket.socket())
            listener.bind(('127.0.0.1', 0))
            listener.listen(4)
            address = listener.getsockname()
        local = listener.getsockname()
        fd = listener.fileno()
        # listen() above is authoritative; SO_ACCEPTCONN is not portable on Darwin.
        check(pool is not None or address[1] != 5037, 'owned_adb_listener')
        active()
        _remaining(start)
        generation = ServiceGeneration()
        policy_args = ['-p', _POLICY]
        if operator is not None:
            from .local_operator import Transfer
            check(sealed and type(operator) is Transfer, 'owned_adb_target')
            # No private locator in process arguments or the application log.
            tmp = stack.enter_context(tempfile.TemporaryDirectory())
            path = Path(tmp)/'child.sb'
            with path.open('xb') as stream:
                os.fchmod(stream.fileno(),0o600)
                stream.write(operator.policy)
            policy_args = ['-f', str(path)]
        command = ['/usr/bin/sandbox-exec', *policy_args, str(binary),
                   '-L', f'acceptfd:{fd}', 'server', 'nodaemon']
        child = None
        try:
            lock=lease._verification_lock
            check(lock.acquire(timeout=_remaining(start)), 'guest_read_deadline')
            try:
                if pool:
                    pool.check_queue()
                active()
                def launch():
                    active()
                    _remaining(start)
                    check(os.path.samestat(image,binary.stat()),'owned_adb_image')
                    _remaining(start)
                    return subprocess.Popen(command, pass_fds=(fd,), close_fds=True, cwd='/',
                                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL,
                                         env=dict(HOME=str(home), ADB_USB='0', ADB_EMU='0',
                                                  ADB_MDNS='0', ADB_REJECT_KILL_SERVER='1'))
                if operator is None:
                    child=launch()
                else:
                    with operator.launch(lease,path,start):
                        child=launch()
            finally:
                lock.release()
            running = True
            def owner_pid(sock, until):
                if pool:
                    return pool.peer(sock, child, image, until)
                return _peer(sock, image, until)

            @contextmanager
            def connected(limit, *, cleanup=False, retained=False):
                limit = min(limit, deadline)
                active()
                check(running and child.poll() is None and listener.getsockname() == local, 'owned_adb_exited')
                with (pool.take(cleanup=cleanup) if pool else socket.create_connection(address, timeout=_remaining(limit))) as sock:
                    def current(call_end=limit):
                        # Only the held selection can be rechecked by an
                        # explicit later cleanup call. Never extend a send.
                        until=min(deadline if retained else limit,call_end)
                        _remaining(until)
                        active()
                        check(running and child.poll() is None and sock.getpeername() == local
                              and owner_pid(sock, until) == child.pid
                              and child.poll() is None, 'owned_adb_peer')
                        _remaining(until)
                    # connect can complete against the queue before adb accepts.
                    while True:
                        try:
                            current()
                            break
                        except ValueError as exc:
                            if str(exc) != 'guest_peer_unverified':
                                raise
                            check(child.poll() is None, 'owned_adb_exited')
                            select.select([], [], [], min(.02, _remaining(limit)))
                    yield sock, current

            attempted=threading.Lock()
            def initial(serial, live, limit, permit):
                check(sealed and callable(permit) and type(serial) is str
                      and hashlib.sha256(serial.encode()).hexdigest()==lease.key
                      and attempted.acquire(False),'owned_adb_target')
                limit=min(limit,deadline)
                with connected(limit) as (sock,current):
                    def final():
                        current()
                        generation.check_live()
                        check(select.select([sock], [], [sock], 0)==([],[],[]),
                              'owned_adb_unexpected_reply')
                    guard=wire_guard(lease,key,live,generation=generation,final=final,
                                     permission=lambda until: permit(sock,until))
                    _connect_once(sock,serial,guard,limit)
                    live()
                    generation.check_live()
                    _remaining(limit)

            @contextmanager
            def selected(serial, live, limit, *, permit=None):
                check(not sealed or callable(permit),'owned_adb_ticket_required')
                check(type(serial) is str and re.fullmatch(r'[A-Za-z0-9_.:\[\]-]{1,128}', serial)
                      and hashlib.sha256(serial.encode()).hexdigest() == lease.key,
                      'owned_adb_target')
                limit=min(limit,deadline)
                live()
                with connected(limit,retained=startup_end is not None) as (sock,current):
                    def final():
                        current()
                        check(select.select([sock], [], [sock], 0) == ([], [], []),
                              'owned_adb_unexpected_reply')
                    permission=(lambda until: permit(sock,until)) if permit is not None else None
                    guard=wire_guard(lease,key,live,generation=generation,final=final,permission=permission)
                    _service(sock,'host:tport:serial:'+serial,limit,guard)
                    tid,=struct.unpack('=Q',_recv(sock,8,limit))
                    check(tid>0,'resource_transport_unconfirmed')
                    current()
                    live()
                    with generation.sending(limit):
                        _remaining(limit)
                    yield sock,dict(reply='OKAY',transport_id=tid),current,child.pid

            @contextmanager
            def measurement(selection, limit, *, cleanup=False):
                # Both ends must belong to our exact foreground process.
                def verify(until=limit):
                    _remaining(until)
                    active()
                    check(running and child.poll() is None and selection.getpeername()==local
                          and owner_pid(selection,until)==child.pid, 'owned_adb_peer')
                verify()
                with connected(limit, cleanup=cleanup) as (sock,current):
                    def both():
                        verify()
                        current()
                    # Initial acquisition stays on its short budget. Only
                    # recheck the already retained pair for later frames.
                    def retained(call_end):
                        until=min(deadline,call_end)
                        verify(until)
                        check(sock.getpeername()==local and owner_pid(sock,until)==child.pid
                              and child.poll() is None,'owned_adb_peer')
                        _remaining(until)
                    both.retained=retained
                    yield sock, both

            def version(limit=deadline):
                limit=min(limit,deadline)
                with connected(limit) as (sock,current):
                    def final():
                        current()
                        check(select.select([sock], [], [sock], 0) == ([], [], []),
                              'owned_adb_unexpected_reply')
                    guard = wire_guard(lease, key, generation=generation, final=final)
                    _service(sock, 'host:version', limit, guard)
                    check(_recv(sock, 8, limit) == b'00040029', 'owned_adb_protocol')
                    active()
                    with generation.sending(limit):
                        check(child.poll() is None, 'owned_adb_exited')
                        return '0029'
            version(start)
            yield _Endpoint(version,selected,measurement,generation,address,sealed,initial if sealed else None)
        finally:
            running = False
            try:
                generation.revoke()
            finally:
                if child is not None:
                    _reap(child)


def _reap(child):
    """Retain the exact handle across an interrupted graceful wait."""
    try:
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=2)
    except BaseException as first:
        try:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=2)
        except BaseException as retry:
            first.add_note('owned_adb_reap_pending: ' + type(retry).__name__)
            first.pending_adb_child = child
        if isinstance(first, subprocess.TimeoutExpired):
            raise ValueError('owned_adb_stop_timeout') from first
        raise
