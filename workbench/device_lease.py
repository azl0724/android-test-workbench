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


def operator_root():
    """The deployed host and original operator use the same on-disk exclusion."""
    import pwd
    if os.getuid() != os.geteuid():
        raise LeaseBlocked('station_lease_account')
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    if not home.is_absolute():
        raise LeaseBlocked('station_lease_account')
    return home / ".local/state/android-test-workbench/device-leases"


class DeviceLease:
    def __init__(self, serial, directory=None):
        if not isinstance(serial, str) or not serial or len(serial) > 512:
            raise ValueError("device_identity")
        self.key = hashlib.sha256(serial.encode()).hexdigest()
        if directory is None and '_workbench_station_v1' in sys.builtin_module_names:
            directory = operator_root()
        self.directory = Path(directory) if directory is not None else (
            Path.home() / ".local/state/android-test-workbench/device-leases")
        self._station_identity = None
        self.fd = self.dirfd = None
        self.acquired = False
        self.finished = False
        self._verification_lock = threading.RLock()
        self.verification_key = None
        self.decision = None
        self._publication = None
        self._release_ready = False

    @contextmanager
    def _claim_lock(self, deadline, clock):
        if type(deadline) not in (int,float) or not math.isfinite(deadline):
            raise LeaseBlocked('verification_binding_invalid')
        if not self._verification_lock.acquire(blocking=False):
            left = deadline - clock()
            if not 0 < left <= threading.TIMEOUT_MAX or not self._verification_lock.acquire(timeout=left):
                raise LeaseBlocked('verification_deadline')
        try:
            yield
        finally:
            self._verification_lock.release()

    @contextmanager
    def verification_claim(self, attempt_key, binding_digest, deadline, clock):
        """Durable at-most-once admission, not a proof of device authorization.

        A reserved or incomplete record is never retried, including across object
        reconstruction. No receipt is reused to authorize another session.
        """
        with self._claim_lock(deadline, clock):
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

    def bind_station(self):
        """Bind the acquired descriptors, not a serial or a claim from HOME."""
        if self._station_identity is None:
            if self.directory != operator_root():
                raise LeaseBlocked('station_lease_directory')
            self._station_identity = self._live_identity()
        self.check_station()
        return self._station_identity

    def check_station(self):
        if self._station_identity is not None and self._station_identity != self._live_identity():
            raise LeaseBlocked('station_lease_changed')

    def _live_identity(self):
        if not self.acquired or self.finished or not self.verification_key:
            raise LeaseBlocked('station_lease_inactive')
        try:
            directory, lock = os.fstat(self.dirfd), os.fstat(self.fd)
            self.private(directory, directory=True)
            self.private(lock)
            state_name = self.key+'.state'
            fd = os.open(state_name, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK, dir_fd=self.dirfd)
            try:
                state = os.fstat(fd)
                self.private(state)
                if os.pread(fd, 4097, 0) != self._active_bytes:
                    raise LeaseBlocked('station_lease_changed')
            finally:
                os.close(fd)
            # A separate shared probe must not succeed. Never repair a lost
            # exclusive lock by re-locking the original descriptor.
            probe = os.open(self.key+'.lock', os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,
                            dir_fd=self.dirfd)
            try:
                if not os.path.samestat(lock, os.fstat(probe)):
                    raise LeaseBlocked('station_lease_changed')
                try:
                    fcntl.flock(probe, fcntl.LOCK_SH|fcntl.LOCK_NB)
                except BlockingIOError:
                    pass
                else:
                    raise LeaseBlocked('station_exclusion_lost')
            finally:
                os.close(probe)
            for opened, name in ((state,state_name), (lock,self.key+'.lock')):
                if not os.path.samestat(opened,os.stat(name,dir_fd=self.dirfd,follow_symlinks=False)):
                    raise LeaseBlocked('station_lease_changed')
            if (not os.path.samestat(directory,self.directory.lstat())
                    or not os.path.samestat(state,self._active_file)):
                raise LeaseBlocked('station_lease_changed')
            return (os.getuid(), directory.st_dev, directory.st_ino, lock.st_dev, lock.st_ino,
                    state.st_dev, state.st_ino, state.st_ctime_ns)
        except OSError:
            raise LeaseBlocked('station_lease_unreadable') from None

    def write_state(self, status, *, phase=None):
        name = self.key + ".state"
        temporary = name + "." + secrets.token_hex(12)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=self.dirfd)
        try:
            with os.fdopen(fd, "wb") as stream:
                state={"schema": "device-lease/1", "status": status}
                if status == "clean" and self.decision is not None:
                    state.update(schema="device-lease/2", decision=self.decision)
                if phase is not None:state["phase"]=phase
                raw = (json.dumps(state) + "\n").encode()
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
                if status == 'active' and phase is None:
                    self._active_file = os.fstat(stream.fileno())
                    self._active_bytes = raw
            os.replace(temporary, name, src_dir_fd=self.dirfd, dst_dir_fd=self.dirfd)
            os.fsync(self.dirfd)
        finally:
            try:
                os.unlink(temporary, dir_fd=self.dirfd)
            except FileNotFoundError:
                pass

    def _require_committed(self, raw, directory, *, reconcile=False):
        # Legacy clean has no decision identity. Preserve it for recovery;
        # neither a missing seal nor one from another attempt proves release.
        try:
            state=json.loads(raw)
        except (ValueError,UnicodeError):
            raise LeaseBlocked("lease_state_damaged") from None
        token=state.get("decision") if isinstance(state,dict) else None
        if (type(token) is not str or len(token)!=64 or any(c not in "0123456789abcdef" for c in token)
                or raw!=(json.dumps(dict(schema="device-lease/2",status="clean",decision=token))+"\n").encode()):
            raise LeaseBlocked("device_quarantined")
        try:
            fd=os.open(self.key+".commit",os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
        except FileNotFoundError:
            raise LeaseBlocked("device_quarantined") from None
        try:
            if reconcile and self._publication and token==self.decision:
                # Only this writer can finish the handoff. A fresh opener
                # never removes a veto, even after an unsuccessful rollback.
                self._complete_publication(fd)
            if os.fstat(fd).st_nlink != 1:
                raise LeaseBlocked("device_quarantined")
            self.private(os.fstat(fd))
            if os.pread(fd,65,0)!=token.encode("ascii"):
                raise LeaseBlocked("device_quarantined")
            # A visible rename is accepted on recovery only after re-sync.
            if not reconcile or not self._publication:
                os.fsync(directory)
        finally:
            os.close(fd)

    def _complete_publication(self, fd):
        pending, veto, original = self._publication
        info = os.fstat(fd)
        if not os.path.samestat(info, original) or os.pread(fd,65,0)!=self.decision.encode('ascii'):
            raise LeaseBlocked('device_quarantined')
        if info.st_nlink == 1 and self._release_ready:
            # Interrupt after the final, already authorized unlink.
            return
        if info.st_nlink != 2 or not os.path.samestat(
                info,os.stat(veto,dir_fd=self.dirfd,follow_symlinks=False)):
            raise LeaseBlocked('device_quarantined')
        try:
            os.stat(pending,dir_fd=self.dirfd,follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise LeaseBlocked('device_quarantined')
        # Keep the second, previously synced link across the fallible
        # confirmation. Only after success is a single link admissible.
        os.fsync(self.dirfd)
        self._release_ready = True
        os.unlink(veto,dir_fd=self.dirfd)

    def commit_finish(self):
        """Last publication under the same flock; old seals never match a new intent."""
        with self._verification_lock:
            if not self.acquired or not self.finished or not self.decision or not self.verification_key:
                raise LeaseBlocked("lease_not_prepared")
            name=self.key+".commit"
            tmp=name+"."+secrets.token_hex(12)
            fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=self.dirfd)
            try:
                with os.fdopen(fd,"wb") as stream:
                    stream.write(self.decision.encode("ascii"))
                    stream.flush()
                    os.fsync(stream.fileno())
                # An extra link vetoes admission independently of .state.
                # Persist it BEFORE exposing the matching seal; never remove
                # it on rollback, even if restoring active fails read-only.
                pending=tmp+'.pending'
                os.link(tmp,pending,src_dir_fd=self.dirfd,dst_dir_fd=self.dirfd,
                        follow_symlinks=False)
                veto=tmp+'.veto'
                os.link(tmp,veto,src_dir_fd=self.dirfd,dst_dir_fd=self.dirfd,
                        follow_symlinks=False)
                os.fsync(self.dirfd)
                os.replace(tmp,name,src_dir_fd=self.dirfd,dst_dir_fd=self.dirfd)
                os.fsync(self.dirfd)
                seal=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=self.dirfd)
                try:
                    self._publication=(pending,veto,os.fstat(seal))
                    os.unlink(pending,dir_fd=self.dirfd)
                    self._complete_publication(seal)
                finally:
                    os.close(seal)
            except BaseException:
                try:os.unlink(tmp,dir_fd=self.dirfd)
                except FileNotFoundError:pass
                raise

    def committed_here(self):
        """Resolve an interrupted publication under the original exclusive lock."""
        with self._verification_lock:
            if not self.acquired or not self.finished or not self.decision:
                return False
            try:
                fd=os.open(self.key+'.state',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,
                           dir_fd=self.dirfd)
                try:
                    self.private(os.fstat(fd))
                    raw=os.pread(fd,4097,0)
                    self._require_committed(raw,self.dirfd,reconcile=True)
                    return json.loads(raw)['decision']==self.decision
                finally:
                    os.close(fd)
            except LeaseBlocked:
                return False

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
            self._require_committed(raw,d)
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
            try:
                self.fd = os.open(self.key + ".lock", os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                  0o600, dir_fd=self.dirfd)
                new_lock=True
            except FileExistsError:
                self.fd=os.open(self.key+".lock",os.O_RDWR|os.O_NOFOLLOW,dir_fd=self.dirfd)
                new_lock=False
            self.private(os.fstat(self.fd))
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise LeaseBlocked("device_busy") from None
            try:
                statefd = os.open(self.key + ".state", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=self.dirfd)
            except FileNotFoundError:
                if not new_lock:raise LeaseBlocked("lease_state_missing") from None
            else:
                with os.fdopen(statefd, "rb") as stream:
                    self.private(os.fstat(stream.fileno()))
                    self._require_committed(stream.read(4097),self.dirfd)
            # Durable intent precedes every device operation/session creation.
            self.write_state("active")
            self.decision = None
            self._publication = None
            self._release_ready = False
            self.acquired = True
            self.finished = False
            self.verification_key = secrets.token_hex(32)
            return self
        except BaseException:
            self.release()
            raise

    def finish(self, *, cleanup_confirmed, transport_quarantined, server_stopped, require_clean=False,
               defer_commit=False):
        with self._verification_lock:
            clean = self._finish(cleanup_confirmed=cleanup_confirmed,transport_quarantined=transport_quarantined,
                                 server_stopped=server_stopped)
            if require_clean and clean is not True:
                raise LeaseBlocked("lease_finish_quarantined")
            if clean and not defer_commit:
                self.commit_finish()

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
        self.check_station()
        self.decision=secrets.token_hex(32)
        try:
            self.write_state("clean")
        except BaseException as first:
            # replace may have succeeded before directory synchronization failed.
            try:
                self.write_state("active", phase="finish_write_failed")
            except BaseException as rollback:
                first.lease_restore_error=rollback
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
        self._station_identity = None

    def __exit__(self, exc_type, *args):
        try:
            if exc_type is not None and self.finished and self.verification_key is not None:
                self.write_state("active",phase="exception_after_finish")
        finally:
            self.release()
