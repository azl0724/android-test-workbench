"""Quarantine reconciliation, evidence collection only. No clean transition."""
import base64
from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
import secrets
import signal

from .device_lease import DeviceLease, LeaseBlocked
from .recovery_listener import automation_listener_snapshot, host_reader_snapshot
from .recovery_identity import identity_snapshot


def stamp(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def inspect_quarantine(lease, *, read_installed_identity=False, attended_serial=None, selection_serial=None,
                       component_serial=None):
    """Snapshot only the product's existing private lock/state pair under flock.

    A free lock, matching serial selector, and stable bytes are observations,
    not authentication of the historical writer or its device-side effects.
    """
    with ExitStack() as stack:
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
                  ('finish_with_pending_exception','exception_after_finish')]
        if raw not in [(json.dumps(v)+'\n').encode() for v in valid]:
            raise LeaseBlocked('lease_recovery_unrecognized_state')
        def stable():
            if (not os.path.samestat(os.fstat(directory),os.stat(lease.directory,follow_symlinks=False))
                or not os.path.samestat(os.fstat(lock),os.stat(lname,dir_fd=directory,follow_symlinks=False))
                or stamp(before)!=stamp(os.stat(name,dir_fd=directory,follow_symlinks=False))
                or os.pread(fd,4097,0)!=raw):
                raise LeaseBlocked('lease_recovery_generation_changed')
        stable()
        # Check exclusion on a second independent open description of the same
        # inode; do not mistake an empty process listing for an acquired lock.
        probe=opened(lname,os.O_RDWR,dir_fd=directory)
        if not os.path.samestat(os.fstat(lock),os.fstat(probe)):
            raise LeaseBlocked('lease_recovery_generation_changed')
        try:fcntl.flock(probe,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:pass
        else:raise LeaseBlocked('lease_recovery_exclusion_unconfirmed')
        if sum((bool(read_installed_identity),attended_serial is not None,selection_serial is not None,
                component_serial is not None))>1:raise LeaseBlocked('mixed_observation')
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
        tmp=audit+'.tmp'
        def stage(component,last_check):
            if component is not None:record['current']['launcher_component_query']=component
            out=None
            try:
                try:
                    # Retain ownership of the created inode even if SIGINT
                    # arrives during open. Restore the caller's signal mask
                    # before writing/syncing or checking any result.
                    oldmask=None if component is None else signal.pthread_sigmask(signal.SIG_BLOCK,{signal.SIGINT})
                    try:out=opened(tmp,os.O_WRONLY|os.O_EXCL|os.O_CREAT,mode=0o600,dir_fd=directory)
                    finally:
                        if oldmask is not None:signal.pthread_sigmask(signal.SIG_SETMASK,oldmask)
                    with os.fdopen(os.dup(out),'wb') as f:
                        f.write((json.dumps(record)+'\n').encode());f.flush();os.fsync(f.fileno())
                    stable()
                    last_check()
                    os.link(tmp,audit,src_dir_fd=directory,dst_dir_fd=directory,follow_symlinks=False)
                except KeyboardInterrupt as exc:
                    if component is None:raise
                    # SIGINT can also arrive on either side of link(2).
                    # Only re-stage if the publication definitely did not occur.
                    try:published=os.stat(audit,dir_fd=directory,follow_symlinks=False)
                    except FileNotFoundError:
                        from .component_commit import _InvalidPublication
                        raise _InvalidPublication from exc
                    if out is None or not os.path.samestat(published,os.fstat(out)):
                        raise LeaseBlocked('lease_recovery_generation_changed') from exc
                os.fsync(directory)
            finally:
                if out is not None:os.unlink(tmp,dir_fd=directory)
        def save(component,last_check):
            if component is None or component.get('status')=='observed':
                return stage(component,last_check)
            from .component_commit import _InvalidPublication
            try:stage(component,last_check)
            except _InvalidPublication:
                # Interrupted before link: retry only the private audit, with
                # the original failure and proven send phase. Never re-query.
                stage(component,last_check)
        if component_serial is not None:
            from .component_commit import observe_and_publish
            result=observe_and_publish(component_serial,lease.key,stable,save)
            return result.get('reason','launcher_component_observed')
        save(None,lambda:None)
        if (read_installed_identity or attended_serial is not None) and observation['status']!='observed':
            return observation['reason']
        return record['reason']
