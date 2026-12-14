"""Quarantine reconciliation, evidence collection only. No clean transition."""
import base64
from contextlib import ExitStack, contextmanager
import fcntl
import hashlib
import json
import os
import secrets
import signal
import threading

from .device_lease import DeviceLease, LeaseBlocked
from .recovery_listener import automation_listener_snapshot, host_reader_snapshot
from .recovery_identity import identity_snapshot


def stamp(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


@contextmanager
def _audit_fd_handoff():
    """Defer the normal CLI interrupt only until the owner holds its FD.

    CPython runs process signal handlers on the main thread even when a
    background thread receives SIGINT. A per-thread signal mask isn't a
    critical section for this handoff. Do not mask any worker or change the
    caller's long-lived signal disposition.
    """
    if threading.current_thread() is not threading.main_thread():
        yield  # Python's SIGINT handler cannot interrupt this thread.
        return
    prior=signal.getsignal(signal.SIGINT)
    if not callable(prior):
        yield  # Preserve ignored/default OS dispositions.
        return
    pending=None
    def remember(signum,frame):
        nonlocal pending
        pending=(signum,frame)
    try:
        signal.signal(signal.SIGINT,remember)
        yield
    finally:
        signal.signal(signal.SIGINT,prior)
        if pending is not None:
            args,pending=pending,None
            prior(*args)  # Deliver once; do not generate another OS signal.


@contextmanager
def _locked_original(lease, component_grant=None):
    """Snapshot only the product's existing private lock/state pair under flock.

    A free lock, matching serial selector, and stable bytes are observations,
    not authentication of the historical writer or its device-side effects.
    """
    with ExitStack() as stack:
        if component_grant is not None:
            component_grant.claim(lease,component=True,qt=True)
        def opened(path,flags,**kwargs):
            fd=os.open(path,flags|os.O_NOFOLLOW|os.O_NONBLOCK,**kwargs)
            stack.callback(os.close,fd)
            return fd
        directory=opened(lease.directory,os.O_RDONLY|os.O_DIRECTORY)
        lease.private(os.fstat(directory),directory=True)
        lname=lease.key+'.lock'
        lock=opened(lname,os.O_RDWR,dir_fd=directory)
        lease.private(os.fstat(lock))
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise LeaseBlocked('device_busy') from None
        name=lease.key+'.state'
        fd=opened(name,os.O_RDONLY,dir_fd=directory)
        before=os.fstat(fd)
        lease.private(before)
        raw=os.pread(fd,4097,0)
        # Unknown formats are not copied to the audit record.
        valid=[{'schema':'device-lease/1','status':'active'}]
        valid += [dict(valid[0],phase=p) for p in
                  ('finish_with_pending_exception','exception_after_finish',
                   'finish_write_failed','lifecycle_finalize_failed')]
        if raw not in [(json.dumps(v)+'\n').encode() for v in valid]:
            raise LeaseBlocked('lease_recovery_unrecognized_state')
        def stable():
            if component_grant is not None:component_grant.check()
            if (not os.path.samestat(os.fstat(directory),os.stat(lease.directory,follow_symlinks=False))
                or not os.path.samestat(os.fstat(lock),os.stat(lname,dir_fd=directory,follow_symlinks=False))
                or stamp(before)!=stamp(os.stat(name,dir_fd=directory,follow_symlinks=False))
                or os.pread(fd,4097,0)!=raw):
                raise LeaseBlocked('lease_recovery_generation_changed')
            if probe is not None:
                try:fcntl.flock(probe,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:pass
                else:raise LeaseBlocked('lease_recovery_exclusion_unconfirmed')
        probe=None
        stable()
        # Check exclusion on a second independent open description of the same
        # inode; do not mistake an empty process listing for an acquired lock.
        probe=opened(lname,os.O_RDWR,dir_fd=directory)
        if not os.path.samestat(os.fstat(lock),os.fstat(probe)):
            raise LeaseBlocked('lease_recovery_generation_changed')
        try:fcntl.flock(probe,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:pass
        else:raise LeaseBlocked('lease_recovery_exclusion_unconfirmed')
        if component_grant is not None:
            component_grant.bind_recovery(stamp(os.fstat(lock)),stamp(before),
                                          hashlib.sha256(raw).hexdigest())
            stable()
        yield directory,opened,stable,lock,before,raw


def inspect_quarantine(lease, *, read_installed_identity=False, attended_serial=None, selection_serial=None,
                       component_serial=None, observe_process=False, helper_serial=None, nomination=None,
                       component_grant=None):
    if component_grant is not None and component_serial is None:
        raise LeaseBlocked('mixed_observation')
    with _locked_original(lease,component_grant) as original:
        directory,opened,stable,lock,before,raw=original
        if sum((bool(read_installed_identity),attended_serial is not None,selection_serial is not None,
                component_serial is not None, bool(observe_process), helper_serial is not None,
                nomination is not None))>1:raise LeaseBlocked('mixed_observation')
        if nomination is not None:
            from .resource_nomination import observe
            return observe(nomination,lease.key,stable)
        if helper_serial is not None:
            from .recovery_helpers import observe
            return observe(helper_serial,lease.key,stable)
        record={'schema':'workbench-quarantine-observation/1','resource_key':lease.key,
                'lock_inode':os.fstat(lock).st_ino,'state_stamp':stamp(before),
                'original_b64':base64.b64encode(raw).decode('ascii'),
                'original_sha256':hashlib.sha256(raw).hexdigest(),
                'historical_writer':'unknown',
                'current':{'workbench_flock':'exclusion_confirmed','host_reader':host_reader_snapshot() if component_serial is None else 'not_sampled',
                           'default_ipv4_automation_listener':automation_listener_snapshot() if component_serial is None else 'not_sampled',
                           'rev1_dispatch_binding':'unverified',
                           'appium_sessions':'unobserved','transport_forwards':'unobserved',
                           'helper_owners':'unobserved','baseline_restorable':'unverified'},
                'decision':'quarantine_retained','reason':'current_handoff_baseline_unverified'}
        if observe_process:
            from .recovery_listener import automation_process_snapshot
            stable()
            record['current']['automation_process']=automation_process_snapshot()
            stable()
        if selection_serial is not None:
            from .transport_selection import observe
            if read_installed_identity or attended_serial is not None:
                raise LeaseBlocked('mixed_observation')
            record['current']['host_selection']=observe(selection_serial,lease.key,stable)
            stable()
        if read_installed_identity or attended_serial is not None:
            # Synchronous, inside the original flock. The selector names only
            # the lock; it cannot authenticate the resource or select a sender.
            stable()
            observation=identity_snapshot(lease.key,secrets.token_hex(32),stable,
                                          attended_serial=attended_serial)
            stable()
            record['current']['installed_identity']=observation
        audit=lease.key+'.reconcile.'+secrets.token_hex(12)
        if component_serial is not None:
            from .component_journal import observe
            limits={} if component_grant is None else {'read_end':component_grant.end}
            return observe(lease,directory,audit,opened,_audit_fd_handoff,component_serial,stable,record,**limits)
        tmp=audit+'.tmp'
        out=opened(tmp,os.O_WRONLY|os.O_EXCL|os.O_CREAT,mode=0o600,dir_fd=directory)
        try:
            with os.fdopen(os.dup(out),'wb') as f:
                f.write((json.dumps(record)+'\n').encode());f.flush();os.fsync(f.fileno())
            stable()
            os.link(tmp,audit,src_dir_fd=directory,dst_dir_fd=directory,follow_symlinks=False)
            os.fsync(directory)
        finally:os.unlink(tmp,dir_fd=directory)
        if (read_installed_identity or attended_serial is not None) and observation['status']!='observed':
            return observation['reason']
        return record['reason']
