"""Quarantine reconciliation, evidence collection only. No clean transition."""
import base64
from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
import secrets

from .device_lease import DeviceLease, LeaseBlocked


def stamp(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def inspect_quarantine(lease):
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
        record={'schema':'workbench-quarantine-observation/1','resource_key':lease.key,
                'lock_inode':os.fstat(lock).st_ino,'state_stamp':stamp(before),
                'original_b64':base64.b64encode(raw).decode('ascii'),
                'original_sha256':hashlib.sha256(raw).hexdigest(),
                'decision':'quarantine_retained','reason':'historical_execution_binding_unverified'}
        audit=lease.key+'.reconcile.'+secrets.token_hex(12)
        tmp=audit+'.tmp'
        out=opened(tmp,os.O_WRONLY|os.O_EXCL|os.O_CREAT,mode=0o600,dir_fd=directory)
        try:
            with os.fdopen(os.dup(out),'wb') as f:
                f.write((json.dumps(record)+'\n').encode());f.flush();os.fsync(f.fileno())
            stable()
            os.link(tmp,audit,src_dir_fd=directory,dst_dir_fd=directory,follow_symlinks=False)
            os.fsync(directory)
        finally:os.unlink(tmp,dir_fd=directory)
        return record['reason']
