"""Finite host-owned ADB connections. No public address or reconnect."""
from contextlib import contextmanager, ExitStack
import os
import secrets
import socket
import stat
import tempfile

from .guest_baseline import _remaining
from .mac_guest_preflight import check, _mapped_image


class SealedListener:
    # Startup, resource selection, measurement, instrumentation, session and
    # terminal legs. Never reopen the pathname or fall back to TCP on depletion.
    SETUP = 5  # version, held selection, builds, idle pair, create
    ACTIVATION = 5  # UID/support baseline, initial transfer, observer launch, record stream, runner
    SESSION = 27  # fixed observed-home round trip
    TERMINAL_STREAMS = 2  # peer DELETE and the separate post-exit sample

    CAPACITY = SETUP + ACTIVATION + SESSION + TERMINAL_STREAMS

    def __init__(self):
        self.address = ('sealed-unix', secrets.token_hex(32))
        self.clients = []
        self.listener = None

    @contextmanager
    def prepared(self, deadline):
        from . import _mac_attended as native
        check(self.listener is None and callable(getattr(native,'sealed_queue',None))
              and callable(getattr(native,'sealed_peer',None)), 'owned_adb_native_unavailable')
        with ExitStack() as stack:
            self.listener = stack.enter_context(socket.socket(socket.AF_UNIX))
            with tempfile.TemporaryDirectory(dir='/tmp') as home:
                info = os.lstat(home)
                check(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
                      and not info.st_mode & 0o077, 'owned_adb_namespace')
                name = os.path.join(home, secrets.token_hex(16))
                self.listener.bind(name)
                self.listener.listen(self.CAPACITY+1)
                for _ in range(self.CAPACITY):
                    client = stack.enter_context(socket.socket(socket.AF_UNIX))
                    client.settimeout(_remaining(deadline))
                    client.connect(name)
                    self.clients.append(client)
                node = os.lstat(name)
                check(stat.S_ISSOCK(node.st_mode) and node.st_nlink == 1
                      and node.st_uid == os.getuid(), 'owned_adb_namespace')
                os.unlink(name)
            # Nobody accepts until after the namespace is gone. Any extra
            # queued client, even if it connected during setup, vetoes launch.
            self.native = native
            self.check_queue()
            yield self.listener

    def check_queue(self):
        check(len(self.clients) == self.CAPACITY
              and self.native.sealed_queue(self.listener.fileno(), self.CAPACITY) is True
              and all(c.getpeername() == self.listener.getsockname() for c in self.clients),
              'owned_adb_queue_changed')

    def take(self, *, cleanup=False):
        check(len(self.clients) > (0 if cleanup else self.TERMINAL_STREAMS) and self.listener.fileno() >= 0,
              'owned_adb_pool_exhausted')
        return self.clients.pop(0)

    def peer(self, sock, child, image, end):
        _remaining(end)
        check(self.native.sealed_peer(sock.fileno(), child.pid) is True, 'guest_peer_unverified')
        pid = _mapped_image(child.pid, image, end)
        check(child.poll() is None and self.native.sealed_peer(sock.fileno(), pid) is True,
              'owned_adb_peer')
        return pid
