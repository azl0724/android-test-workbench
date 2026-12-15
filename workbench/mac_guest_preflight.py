"""Read-only local ADB preflight; no adb invocation, endpoint or trust flags."""
import ctypes
import errno
from contextlib import closing,ExitStack
import json
import os
from pathlib import Path
import select
import socket
import struct
import subprocess
import sys
import time

from .device_lease import DeviceLease
from .driver_runtime import RuntimeMismatch, verify_platform_payload
from .guest_baseline import GuestBaselineError, LockedGuestBaseline, ServiceGeneration, _remaining, _recv, _service, wire_guard


def check(condition, reason):
    if not condition:
        raise GuestBaselineError(reason)


class _ReadOnlyLease(DeviceLease):
    """Same lock namespace. Only this no-session control flow can finish it."""
    def finish_read_only_preflight(self):
        check(self.acquired and not self.finished,'guest_lease_changed')
        self.finish(cleanup_confirmed=True,transport_quarantined=False,
                    server_stopped=True,require_clean=True)


def _lsof(args, deadline):
    p = subprocess.run(['/usr/sbin/lsof', '-nP', '-a', *args],
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                       timeout=_remaining(deadline), env={'LC_ALL':'C'})
    check(p.returncode == 0, 'guest_peer_unverified')
    return p.stdout.decode('utf-8','strict').splitlines()


def _peer(sock, binary, deadline):
    # Look up the accepted end of THIS connection, not just a listener.
    local=sock.getsockname(); remote=sock.getpeername()
    wanted=f'n{remote[0]}:{remote[1]}->{local[0]}:{local[1]}'
    rows=_lsof(['-iTCP:'+str(local[1]),'-sTCP:ESTABLISHED','-Fpun'],deadline)
    matches=[]; pid=uid=None
    for row in rows:
        if row.startswith('p'): pid,uid=int(row[1:]),None
        elif row.startswith('u'): uid=int(row[1:])
        elif row==wanted: matches.append((pid,uid))
    check(len(matches)==1 and matches[0][1]==os.getuid(),'guest_peer_unverified')
    pid=matches[0][0]
    return _mapped_image(pid,binary,deadline)


def _mapped_image(pid,binary,deadline):
    buf=ctypes.create_string_buffer(4096)
    check(ctypes.CDLL('/usr/lib/libproc.dylib').proc_pidpath(pid,buf,len(buf))>0,'guest_peer_image')
    image=os.stat(os.fsdecode(buf.value))
    check(os.path.samestat(image,binary),'guest_peer_image')
    rows=_lsof(['-p',str(pid),'-d','txt','-FfDi'],deadline)
    dev=None
    for row in rows:
        if row.startswith('f'): dev=None
        elif row.startswith('D'): dev=int(row[1:],16)
        elif row.startswith('i') and dev==binary.st_dev and int(row[1:])==binary.st_ino:
            return pid
    raise GuestBaselineError('guest_peer_image')


def _platform_pin():
    return json.loads(Path(__file__).with_name('driver_toolchain_pin.json').read_bytes())['sdk']['platform-tools']


def _verify_platform(platform, pin):
    try:
        verify_platform_payload(platform, pin)
    except RuntimeMismatch as exc:
        raise GuestBaselineError(str(exc)) from exc


_LOCAL_PEER=('127.0.0.1',5037)


def _open_peer(lease,key,deadline,live):
    sock=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
    try:
        sock.setblocking(False)
        lock=lease._verification_lock
        def valid():
            live()
            check(key and key==lease.verification_key and lease.acquired and not lease.finished,
                  'guest_lease_changed')
            _remaining(deadline)
        check(lock.acquire(timeout=_remaining(deadline)),'guest_read_deadline')
        try:
            valid()
            rc=sock.connect_ex(_LOCAL_PEER)
        finally:
            lock.release()
        if rc in (errno.EINPROGRESS,errno.EWOULDBLOCK,errno.EINTR):
            check(select.select([],[sock],[],_remaining(deadline))[1],'guest_read_deadline')
            rc=sock.getsockopt(socket.SOL_SOCKET,socket.SO_ERROR)
        check(rc==0,'guest_peer_unverified')
        valid()
        return sock
    except BaseException:
        sock.close()
        raise


def _service_owner_generation():
    # EVFILT_PROC is retrospective. Even a fresh sample cannot serialize
    # another process's exec/exit with a send on an already-open socket.
    # No production service owner currently supplies a cooperative send gate.
    raise GuestBaselineError('guest_service_owner_generation_unavailable')


def read_preflight(profile, limits, *, qt_release=False, grant=None):
    check(sys.platform=='darwin','guest_mac_peer_verifier_unavailable')
    if grant is not None:grant.check()
    elif '_workbench_station_v1' in sys.builtin_module_names:
        raise GuestBaselineError('guest_original_resource_authority_unavailable')
    generation=_service_owner_generation()
    check(type(generation) is ServiceGeneration,'guest_generation_required')
    serial=profile['serial']
    check(serial.isascii() and serial.isprintable() and not any(c.isspace() for c in serial),
          'guest_serial_binding')
    with ExitStack() as stack:
        if qt_release:
            from .qt_adb_release import official_qt_adb
            exe,image_stable=stack.enter_context(official_qt_adb())
        else:
            platform=Path(profile['runtime']['sdk'])/'platform-tools'
            exe=stack.enter_context((platform/'adb').open('rb'))
            _verify_platform(platform,_platform_pin())
            def image_stable():
                check(os.path.samestat(os.fstat(exe.fileno()),(platform/'adb').stat()),'guest_toolchain_pin')
        image_stable()
        binary=os.fstat(exe.fileno())
        deadline=time.monotonic()+min(30,limits['max_seconds'])
        if grant is not None:
            deadline=min(deadline,grant.end)
            grant.check()
        with _ReadOnlyLease(serial) as lease, closing(select.kqueue()) as watch:
            if grant is not None:
                grant.claim(lease,component=False,qt=qt_release)
            _remaining(deadline)
            owner=None
            key=lease.verification_key
            revoked=False
            def live():
                nonlocal revoked
                check(not revoked and key==lease.verification_key and lease.acquired and not lease.finished,
                      'guest_lease_changed')
                image_stable()
                if grant is not None:
                    lease.check_station()
                    grant.check()
                revoked=bool(watch.control(None,1,0))
                if revoked:generation.revoke()
                check(not revoked,'guest_service_changed')
            def connect(_timeout):
                nonlocal owner
                sock=_open_peer(lease,key,deadline,live)
                try:
                    pid=_peer(sock,binary,deadline)
                    if owner is None:
                        watch.control([select.kevent(pid,filter=select.KQ_FILTER_PROC,flags=select.KQ_EV_ADD,
                                                     fflags=select.KQ_NOTE_EXIT|select.KQ_NOTE_EXEC)],0,0)
                        owner=pid
                        check(_peer(sock,binary,deadline)==pid,'guest_service_changed')
                    check(pid==owner,'guest_service_changed')
                    live()
                    return sock
                except BaseException:
                    sock.close()
                    raise
            def commit():
                grant.check()
                lease.check_station()
                check(not watch.control(None,1,0),'guest_service_changed')
                _remaining(min(deadline,grant.end))
            final=commit if grant is not None else None
            guard=wire_guard(lease,key,live,generation=generation,final=final)
            with connect(None) as sock:
                _service(sock,'host:tport:serial:'+serial,deadline,guard)
                transport=struct.unpack('=Q',_recv(sock,8,deadline))[0]
            check(transport>0,'guest_transport_binding')
            with connect(None) as sock:
                _service(sock,f'host-transport-id:{transport}:get-serialno',deadline,guard)
                header=_recv(sock,4,deadline)
                check(all(c in b'0123456789abcdefABCDEF' for c in header) and
                      int(header,16)==len(serial),'guest_transport_binding')
                check(_recv(sock,len(serial),deadline)==serial.encode('ascii'),'guest_transport_binding')
            facts=LockedGuestBaseline(lease,serial,transport,connect,live,
                                      generation=generation,final=final).read(deadline)
            live()
            _remaining(deadline)
            # This phase dispatched only reads; never call session finish with
            # fabricated DELETE/server confirmations. Unknown errors quarantine.
            lease.finish_read_only_preflight()
            if grant is not None:grant.check()
            return facts
