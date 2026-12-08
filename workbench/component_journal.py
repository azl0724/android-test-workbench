"""Private component audit. A directory entry is a locator, never a write capability."""
import json
import os

from .device_lease import LeaseBlocked


def _line(value):
    return json.dumps(value,ensure_ascii=True,separators=(',',':')).encode()+b'\n'


def observe(lease,directory,name,opened,defer,serial,stable,record):
    from .component_commit import observe_and_publish,_InvalidPublication
    # O_EXCL is the only namespace mutation. Never reopen, truncate, rename,
    # link, or unlink this name, even to recover from cancellation.
    fd=None
    def append(data):
        if os.write(fd,data)!=len(data):raise LeaseBlocked('component_audit_short_write')
        os.fsync(fd)
    def attached():
        st=os.fstat(fd)
        try:named=os.stat(name,dir_fd=directory,follow_symlinks=False)
        except FileNotFoundError:raise LeaseBlocked('component_audit_detached') from None
        if not os.path.samestat(st,named) or st.st_nlink!=1:
            raise LeaseBlocked('component_audit_detached')
    def guard():
        stable()
        attached()
    def save(value,last_check):
        success=value['status']=='observed'
        data=_line({'event':'final','launcher_component_query':value})
        offset=None
        try:
            if success:
                guard()
                with defer():append(_line({'event':'received','send_phase':'committed_unconfirmed'}))
                last_check()
                attached()
            offset=os.fstat(fd).st_size
            append(data)
        except KeyboardInterrupt as exc:
            # The single complete LF-terminated append publishes. Resolve an
            # ambiguous return only by reading back this same owned FD.
            actual=b'' if offset is None else os.pread(fd,len(data)+1,offset)
            if actual==data:os.fsync(fd)
            elif actual:raise LeaseBlocked('component_audit_partial_terminal') from exc
            elif success:raise _InvalidPublication from exc
            else:append(data)  # persist the prior failure; no device operation
        except LeaseBlocked as exc:
            if not success or str(exc)!='component_audit_detached':raise
            raise _InvalidPublication from exc
        attached()

    try:
        with defer():
            fd=opened(name,os.O_RDWR|os.O_APPEND|os.O_CREAT|os.O_EXCL,mode=0o600,dir_fd=directory)
            st=os.fstat(fd);lease.private(st)
            append(_line({'schema':'workbench-component-journal/1','event':'intent',
                          'inode':[st.st_dev,st.st_ino],'send_phase':'possibly_sent',
                          'observation':record}))
            os.fsync(directory)
    except KeyboardInterrupt:
        if fd is None:raise
        failure={'status':'unconfirmed','reason':'component_cancelled','send_phase':'not_sent'}
        save(failure,lambda:None)
        return failure['reason']
    result=observe_and_publish(serial,lease.key,guard,save)
    return result.get('reason','launcher_component_observed')
