"""Read-only local ADB preflight; no adb invocation, endpoint or trust flags."""
import ctypes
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
import xml.etree.ElementTree as ET

from .device_lease import DeviceLease
from .driver_runtime import tree_digest, _tree_digest
from .guest_baseline import GuestBaselineError, LockedGuestBaseline, _remaining, _recv, _service, wire_guard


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


def _verify_platform(platform, pin):
    if tree_digest(platform)==pin:
        return
    # Only non-executable SDK inventory may be outside the frozen payload.
    # The installed directory digest is never used as a new trust root.
    check(_tree_digest(platform,sdk_inventory=True)==pin,'guest_toolchain_pin')
    with (platform/'package.xml').open('rb') as inventory:
        raw=inventory.read(65537)
    check(len(raw)<=65536 and b'<!' not in raw and b'\x00' not in raw,'guest_toolchain_metadata')
    try:
        pkg,=ET.fromstring(raw).findall('localPackage')
        revision='.'.join(pkg.findtext('revision/'+k,'') for k in ('major','minor','micro'))
        check(pkg.get('path')=='platform-tools' and pkg.get('obsolete')=='false' and
              ('Pkg.Revision='+revision) in (platform/'source.properties').read_text().splitlines(),
              'guest_toolchain_metadata')
    except (ET.ParseError,ValueError) as exc:
        raise GuestBaselineError('guest_toolchain_metadata') from exc
    result=subprocess.run(['/usr/bin/codesign','--verify','--strict','--all-architectures',
        '-R=anchor apple generic and certificate leaf[subject.OU] = "EQHXZ8M8AV" and identifier "adb"',
        str(platform/'adb')],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
    check(result.returncode==0,'guest_toolchain_signature')


def read_preflight(profile, limits, *, qt_release=False):
    check(sys.platform=='darwin','guest_mac_peer_verifier_unavailable')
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
        with _ReadOnlyLease(serial) as lease, closing(select.kqueue()) as watch:
            _remaining(deadline)
            owner=None
            def live():
                image_stable()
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
            guard=wire_guard(lease,lease.verification_key,live)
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
            facts=LockedGuestBaseline(lease,serial,transport,connect,live).read(deadline)
            live()
            _remaining(deadline)
            # This phase dispatched only reads; never call session finish with
            # fabricated DELETE/server confirmations. Unknown errors quarantine.
            lease.finish_read_only_preflight()
            return facts
