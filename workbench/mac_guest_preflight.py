"""Read-only local ADB preflight; no adb invocation, endpoint or trust flags."""
import ctypes
from contextlib import closing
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
from .driver_runtime import tree_digest
from .guest_baseline import GuestBaselineError, LockedGuestBaseline, _remaining, _recv, _service


def check(condition, reason):
    if not condition:
        raise GuestBaselineError(reason)


class _ReadOnlyLease(DeviceLease):
    """Same lock namespace. Only this no-session control flow can finish it."""
    def finish_read_only_preflight(self):
        check(self.acquired and not self.finished,'guest_lease_changed')
        self.write_state('clean')
        self.finished=True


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


def read_preflight(profile, limits):
    check(sys.platform=='darwin','guest_mac_peer_verifier_unavailable')
    serial=profile['serial']
    check(serial.isascii() and serial.isprintable() and not any(c.isspace() for c in serial),
          'guest_serial_binding')
    platform=Path(profile['runtime']['sdk'])/'platform-tools'
    pin=_platform_pin()
    with (platform/'adb').open('rb') as exe:
        binary=os.fstat(exe.fileno())
        check(tree_digest(platform)==pin and os.path.samestat(binary,(platform/'adb').stat()),'guest_toolchain_pin')
        with _ReadOnlyLease(serial) as lease, closing(select.kqueue()) as watch:
            deadline=time.monotonic()+min(30,limits['max_seconds'])
            owner=None
            def live():
                check(lease.acquired and not lease.finished and not watch.control(None,1,0),'guest_service_changed')
            def connect(_timeout):
                nonlocal owner
                live()
                sock=socket.create_connection(('127.0.0.1',5037),timeout=_remaining(deadline))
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
            with connect(None) as sock:
                _service(sock,'host:tport:serial:'+serial,deadline)
                transport=struct.unpack('=Q',_recv(sock,8,deadline))[0]
            check(transport>0,'guest_transport_binding')
            with connect(None) as sock:
                _service(sock,f'host-transport-id:{transport}:get-serialno',deadline)
                header=_recv(sock,4,deadline)
                check(all(c in b'0123456789abcdefABCDEF' for c in header) and
                      int(header,16)==len(serial),'guest_transport_binding')
                check(_recv(sock,len(serial),deadline)==serial.encode('ascii'),'guest_transport_binding')
            facts=LockedGuestBaseline(lease,serial,transport,connect).read(deadline)
            live()
            # This phase dispatched only reads; never call session finish with
            # fabricated DELETE/server confirmations. Unknown errors quarantine.
            lease.finish_read_only_preflight()
            return facts
