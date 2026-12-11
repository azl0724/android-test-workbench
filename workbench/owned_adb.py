"""Mac foreground ADB owner. Host-only: no outbound connects or device commands.

This is NOT a grant for an external listener, an Appium endpoint, or a way to
turn a guest preflight into a session. Only the inherited listener is allowed.
"""
import hashlib
import os
from pathlib import Path
import platform
import pwd
import select
import socket
import stat
import subprocess
import sys
from contextlib import contextmanager

from .guest_baseline import ServiceGeneration, _remaining, _recv, _service, wire_guard
from .mac_guest_preflight import _peer, _platform_pin, _verify_platform, check

_ADB = '8f2fa7dbc3f4e09f5610874b419cfaafa8d8bb91cde80a75df2f2325335c8899'
# Additional child-only restrictions, including no key creation or update.
_POLICY = '(version 1)(allow default)(deny network-outbound)(deny network-bind)(deny file-write*)'


@contextmanager
def host_owner(lease, platform_tools, deadline):
    """Yield only a bounded host:version operation on this child's socket."""
    check(sys.platform == 'darwin' and platform.machine() == 'arm64', 'owned_adb_platform')
    key = lease.verification_key
    running = False
    def active():
        check(key and lease.acquired and not lease.finished and lease.verification_key == key,
              'guest_lease_changed')
        _remaining(deadline)
    active()
    root = Path(platform_tools).resolve(strict=True)
    binary = root / 'adb'
    _verify_platform(root, _platform_pin())
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    identity = (home / '.android' / 'adbkey').lstat()
    check(stat.S_ISREG(identity.st_mode) and identity.st_uid == os.getuid()
          and not identity.st_mode & 0o077 and identity.st_nlink == 1, 'owned_adb_identity')
    with binary.open('rb') as exe, socket.socket() as listener:
        image = os.fstat(exe.fileno())
        check(hashlib.file_digest(exe, 'sha256').hexdigest() == _ADB, 'owned_adb_image')
        listener.bind(('127.0.0.1', 0))
        listener.listen(4)
        address = listener.getsockname()
        fd = listener.fileno()
        # listen() above is authoritative; SO_ACCEPTCONN is not portable on Darwin.
        check(address[1] != 5037, 'owned_adb_listener')
        active()
        generation = ServiceGeneration()
        child = subprocess.Popen(['/usr/bin/sandbox-exec', '-p', _POLICY, str(binary),
                                  '-L', f'acceptfd:{fd}', 'server', 'nodaemon'],
                                 pass_fds=(fd,), close_fds=True, cwd='/',
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL,
                                 env=dict(HOME=str(home), ADB_USB='0', ADB_EMU='0',
                                          ADB_MDNS='0', ADB_REJECT_KILL_SERVER='1'))
        try:
            running = True
            def version():
                active()
                check(running and child.poll() is None and listener.getsockname() == address, 'owned_adb_exited')
                with socket.create_connection(address, timeout=_remaining(deadline)) as sock:
                    def current():
                        active()
                        check(child.poll() is None and sock.getpeername() == address
                              and _peer(sock, image, deadline) == child.pid
                              and child.poll() is None, 'owned_adb_peer')
                    # connect can complete against the queue before adb accepts.
                    while True:
                        try:
                            current()
                            break
                        except ValueError as exc:
                            if str(exc) != 'guest_peer_unverified':
                                raise
                            check(child.poll() is None, 'owned_adb_exited')
                            select.select([], [], [], min(.02, _remaining(deadline)))
                    def final():
                        current()
                        check(select.select([sock], [], [sock], 0) == ([], [], []),
                              'owned_adb_unexpected_reply')
                    guard = wire_guard(lease, key, generation=generation, final=final)
                    _service(sock, 'host:version', deadline, guard)
                    check(_recv(sock, 8, deadline) == b'00040029', 'owned_adb_protocol')
                    active()
                    with generation.sending(deadline):
                        check(child.poll() is None, 'owned_adb_exited')
                        return '0029'
            version()
            yield version
        finally:
            running = False
            generation.revoke()
            if child.poll() is None:
                child.terminate()
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=2)
                raise ValueError('owned_adb_stop_timeout')
