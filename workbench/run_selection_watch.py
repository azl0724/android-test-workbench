"""Attempt-local selection monitor. Not an ADB server or session authority.

The worker inherits only a private control stream and a duplicate of the
already selected stream. Never read/write the latter, including on shutdown.
Readability (even transient) permanently invalidates this monitor generation.
"""
import fcntl
import hashlib
import os
from pathlib import Path
import select
import socket
import struct
import subprocess
import time
from contextlib import contextmanager

_INIT = struct.Struct('!dQQQQQ32s32s')
_HELLO = struct.Struct('!Q32s')
_PING = struct.Struct('!Q32s')


def _receive(sock, size, end):
    data = bytearray()
    while len(data) < size:
        left = end - time.monotonic()
        if left <= 0:
            raise ValueError('selection_watch_deadline')
        sock.settimeout(left)
        block = sock.recv(size - len(data))
        if not block:
            raise ValueError('selection_watch_lost')
        data.extend(block)
    return bytes(data)


def _watch(control):
    raw = _receive(control, _INIT.size, time.monotonic() + 5)
    end, dev, ino, lock_dev, lock_ino, tid, resource, attempt = _INIT.unpack(raw)
    name = resource.hex()
    nonce = os.urandom(32)
    generation = hashlib.sha256(raw + nonce).digest()
    lock = os.open(name + '.lock', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)

    def current():
        directory = os.stat('.')
        actual = os.fstat(lock)
        if ((directory.st_dev, directory.st_ino) != (dev, ino)
                or (actual.st_dev, actual.st_ino) != (lock_dev, lock_ino)
                or not os.path.samestat(actual, os.lstat(name + '.lock'))
                or actual.st_nlink != 1 or not tid or time.monotonic() >= end):
            return False
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            pass  # Another description holds the lock. Parent checks its own lease.
        else:
            fcntl.flock(lock, fcntl.LOCK_UN)
            return False
        return select.select([0], [], [0], 0) == ([], [], [])

    try:
        if not current():
            return
        control.sendall(_HELLO.pack(os.getpid(), nonce))
        seq = 0
        while time.monotonic() < end:
            ready, _, errors = select.select([0, control], [], [0], max(0, end - time.monotonic()))
            if errors or 0 in ready or control not in ready:
                return
            seq += 1
            ping = _receive(control, _PING.size, end)
            if ping != _PING.pack(seq, generation) or not current():
                return
            control.sendall(hashlib.sha256(ping).digest())
    finally:
        os.close(lock)


@contextmanager
def watch_selection(lease, selected, tid, end, *, startup_end=None):
    """An additional veto; never substitute this lifetime for the ADB owner's."""
    start=end if startup_end is None else min(end,startup_end)
    key = lease.verification_key
    directory, lock = os.fstat(lease.dirfd), os.fstat(lease.fd)
    if not key or type(tid) is not int or not 0 < tid < 2**64 or time.monotonic() >= start:
        raise ValueError('selection_watch_binding')
    raw = _INIT.pack(end, directory.st_dev, directory.st_ino, lock.st_dev, lock.st_ino,
                     tid, bytes.fromhex(lease.key), hashlib.sha256(key.encode()).digest())
    local, remote = socket.socketpair()
    with local, remote:
        from .station_worker import interpreter
        command=[interpreter(), '-I', '-S', '-B', str(Path(__file__).resolve())]
        if time.monotonic()>=start:
            raise ValueError('selection_watch_binding')
        child = subprocess.Popen(command,
                                 stdin=selected, stdout=remote, stderr=subprocess.DEVNULL,
                                 cwd=lease.directory, close_fds=True, env={})
        remote.close()
        try:
            local.settimeout(max(0, start - time.monotonic()))
            local.sendall(raw)
            pid, nonce = _HELLO.unpack(_receive(local, _HELLO.size, start))
            if pid != child.pid:
                raise ValueError('selection_watch_process')
            generation = hashlib.sha256(raw + nonce).digest()
            seq = 0

            def check(limit):
                nonlocal seq
                deadline = min(end, limit)
                def stable():
                    if (child.poll() is not None or not lease.acquired or lease.finished
                            or key != lease.verification_key or time.monotonic() >= deadline
                            or not os.path.samestat(lock, os.fstat(lease.fd))):
                        raise ValueError('selection_watch_lost')
                try:
                    stable()
                    seq += 1
                    ping = _PING.pack(seq, generation)
                    local.settimeout(max(0, deadline - time.monotonic()))
                    local.sendall(ping)
                    if _receive(local, 32, deadline) != hashlib.sha256(ping).digest():
                        raise ValueError('selection_watch_generation')
                    stable()
                except BaseException:
                    local.close()
                    raise

            check(start)
            yield check
        finally:
            local.close()
            try:
                child.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == '__main__':
    with socket.socket(fileno=1) as channel:
        _watch(channel)
