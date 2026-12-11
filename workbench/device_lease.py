"""Host-local cooperative device exclusion with durable crash quarantine.

This is not a device authorization or a distributed lock. All workbench attempts
on a host must share this directory and canonical ADB serial. Lock files are
never unlinked, and an abandoned active state is never automatically cleared.
"""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import stat
import sys
import threading
import math
from contextlib import contextmanager


class LeaseBlocked(ValueError):
    pass


class DeviceLease:
    def __init__(self, serial, directory=None):
        if not isinstance(serial, str) or not serial or len(serial) > 512:
            raise ValueError("device_identity")
        self.key = hashlib.sha256(serial.encode()).hexdigest()
        self.directory = Path(directory) if directory is not None else (
            Path.home() / ".local/state/android-test-workbench/device-leases")
        self.fd = self.dirfd = None
        self.acquired = False
        self.finished = False
        self._verification_lock = threading.RLock()
        self.verification_key = None

    @contextmanager
    def verification_claim(self, attempt_key, binding_digest, deadline, clock):
        """Durable at-most-once admission, not a proof of device authorization.

        A reserved or incomplete record is never retried, including across object
        reconstruction. No receipt is reused to authorize another session.
        """
        with self._verification_lock:
            if not self.acquired or self.finished or self.verification_key is None:
                raise LeaseBlocked('verification_lease_inactive')
            if (not isinstance(attempt_key,str) or not 0 < len(attempt_key) <= 256 or
                    not isinstance(binding_digest,str) or len(binding_digest)!=64 or
                    any(c not in '0123456789abcdef' for c in binding_digest) or
                    type(deadline) not in (int,float) or not math.isfinite(deadline)):
                raise LeaseBlocked('verification_binding_invalid')
            def fresh():
                now=clock()
                if type(now) not in (int,float) or not math.isfinite(now) or now>=deadline:
                    raise LeaseBlocked('verification_deadline')
            fresh()
            suffix=hashlib.sha256(attempt_key.encode()).hexdigest()
            name=self.key+'.verification.'+suffix
            try:
                fd=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=self.dirfd)
            except FileExistsError:
                raise LeaseBlocked('verification_already_reserved_or_unknown') from None
            # Keep even a partial file after write/fsync failure: unknown != retryable.
            with os.fdopen(fd,'wb') as stream:
                stream.write(json.dumps(dict(schema='helper-admission-intent/1',
                    device=self.key,lease=self.verification_key,attempt=suffix,
                    binding=binding_digest,status='reserved')).encode())
                stream.flush();os.fsync(stream.fileno())
            os.fsync(self.dirfd)
            fresh()
            yield

    @staticmethod
    def private(info, directory=False):
        expected = stat.S_ISDIR if directory else stat.S_ISREG
        if (not expected(info.st_mode) or info.st_uid != os.getuid() or
                info.st_mode & 0o077 or not directory and info.st_nlink != 1):
            raise LeaseBlocked("lease_storage_not_private")

    def write_state(self, status, *, phase=None):
        name = self.key + ".state"
        temporary = name + "." + secrets.token_hex(12)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=self.dirfd)
        try:
            with os.fdopen(fd, "wb") as stream:
                state={"schema": "device-lease/1", "status": status}
                if phase is not None:state["phase"]=phase
                stream.write((json.dumps(state) + "\n").encode())
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, name, src_dir_fd=self.dirfd, dst_dir_fd=self.dirfd)
            os.fsync(self.dirfd)
        finally:
            try:
                os.unlink(temporary, dir_fd=self.dirfd)
            except FileNotFoundError:
                pass

    def inspect_prior_state(self):
        """Read-only veto for normal session entry. Never a grant or reservation.

        The later mandatory __enter__ rechecks under its *own* exclusive lock
        before creating intent. A clean/missing local record says nothing about
        guest ownership, external users, or independent device authority.
        """
        from contextlib import ExitStack
        flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK
        with ExitStack() as stack:
            def opened(path,flags,**kw):
                fd=os.open(path,flags,**kw);stack.callback(os.close,fd);return fd
            try:d=opened(self.directory,flags|os.O_DIRECTORY)
            except FileNotFoundError:return 'no_prior_record'
            self.private(os.fstat(d),directory=True)
            try:lock=opened(self.key+'.lock',flags,dir_fd=d)
            except FileNotFoundError:
                try:os.stat(self.key+'.state',dir_fd=d,follow_symlinks=False)
                except FileNotFoundError:return 'no_prior_record'
                raise LeaseBlocked('lease_state_without_lock') from None
            self.private(os.fstat(lock))
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise LeaseBlocked('device_busy') from None
            try:fd=opened(self.key+'.state',flags,dir_fd=d)
            except FileNotFoundError:raise LeaseBlocked('lease_state_missing') from None
            self.private(os.fstat(fd))
            raw=os.pread(fd,4097,0)
            if raw!=(json.dumps({'schema':'device-lease/1','status':'clean'})+'\n').encode():
                raise LeaseBlocked('device_quarantined')
            if not all(os.path.samestat(os.fstat(f),s) for f,s in (
                    (d,os.stat(self.directory,follow_symlinks=False)),
                    (lock,os.stat(self.key+'.lock',dir_fd=d,follow_symlinks=False)),
                    (fd,os.stat(self.key+'.state',dir_fd=d,follow_symlinks=False)))):
                raise LeaseBlocked('lease_recovery_generation_changed')
            return 'prior_clean_record'

    def __enter__(self):
        if self.fd is not None or self.acquired:
            raise LeaseBlocked("lease_reentered")
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            self.dirfd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            self.private(os.fstat(self.dirfd), directory=True)
            self.fd = os.open(self.key + ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
                              0o600, dir_fd=self.dirfd)
            self.private(os.fstat(self.fd))
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise LeaseBlocked("device_busy") from None
            try:
                statefd = os.open(self.key + ".state", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=self.dirfd)
            except FileNotFoundError:
                state = None
            else:
                with os.fdopen(statefd, "rb") as stream:
                    self.private(os.fstat(stream.fileno()))
                    try:
                        state = json.loads(stream.read(4097))
                    except (ValueError, UnicodeError):
                        raise LeaseBlocked("lease_state_damaged") from None
                if state != {"schema": "device-lease/1", "status": "clean"}:
                    raise LeaseBlocked("device_quarantined")
            # Durable intent precedes every device operation/session creation.
            self.write_state("active")
            self.acquired = True
            self.finished = False
            self.verification_key = secrets.token_hex(32)
            return self
        except BaseException:
            self.release()
            raise

    def finish(self, *, cleanup_confirmed, transport_quarantined, server_stopped, require_clean=False):
        with self._verification_lock:
            clean = self._finish(cleanup_confirmed=cleanup_confirmed,transport_quarantined=transport_quarantined,
                                 server_stopped=server_stopped)
            if require_clean and clean is not True:
                raise LeaseBlocked("lease_finish_quarantined")

    def _finish(self, *, cleanup_confirmed, transport_quarantined, server_stopped):
        if not self.acquired or self.finished:
            raise LeaseBlocked("lease_not_active")
        if cleanup_confirmed is not True or transport_quarantined is not False or server_stopped is not True:
            raise LeaseBlocked("cleanup_unverified")
        if sys.exc_info()[0] is not None:
            # A finally block is unwinding, not normal verified finalization.
            # Never expose an intermediate clean file, even if killed here.
            self.write_state("active",phase="finish_with_pending_exception")
            self.finished=True
            self.verification_key=None
            return False
        try:
            self.write_state("clean")
        except BaseException as first:
            # replace may have succeeded before directory synchronization failed.
            try:
                self.write_state("active", phase="finish_write_failed")
            except BaseException as rollback:
                first.add_note("lease_restore_failed: " + type(rollback).__name__)
            raise
        self.finished = True
        return True

    def release(self):
        with self._verification_lock:
            self._release()

    def _release(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        if self.dirfd is not None:
            os.close(self.dirfd)
            self.dirfd = None
        self.acquired = False
        self.verification_key = None

    def __exit__(self, exc_type, *args):
        try:
            if exc_type is not None and self.finished and self.verification_key is not None:
                self.write_state("active",phase="exception_after_finish")
        finally:
            self.release()
