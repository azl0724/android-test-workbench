"""Passive Darwin host snapshot. Never connects to the listener or starts adb."""
import os
import subprocess
import sys
import time


def _listener(deadline):
    left=deadline-time.monotonic()
    if left<=0:return 'timeout',None
    result=subprocess.run(['/usr/sbin/lsof','-nP','-a','-i4TCP:5037','-sTCP:LISTEN','-Fpufn'],
                          capture_output=True,timeout=left,env={'LC_ALL':'C'})
    if result.stderr:return 'incomplete',None
    if result.returncode==1 and not result.stdout:return 'not_visible',None
    if result.returncode!=0:return 'unreadable',None
    pid=uid=fd=None
    rows=[]
    for line in result.stdout.splitlines():
        if line.startswith(b'p'):
            pid=int(line[1:]);uid=fd=None
        elif line.startswith(b'u'):uid=int(line[1:])
        elif line.startswith(b'f'):fd=line[1:]
        elif line.startswith(b'n'):rows.append((pid,uid,fd,line[1:]))
    if len(rows)!=1:return 'incomplete',None
    pid,uid,fd,address=rows[0]
    if address!=b'127.0.0.1:5037' or uid!=os.getuid() or not fd or not pid or pid<=0:
        return 'visible_unattributed',None
    return 'loopback_visible',(pid,uid,fd)


def host_reader_snapshot():
    result={'listener':'unsupported','image':'not_verified'}
    if sys.platform!='darwin':return result
    from .mac_guest_preflight import _mapped_image
    from .qt_adb_release import official_qt_adb
    deadline=time.monotonic()+4
    try:
        status,identity=_listener(deadline)
        result['listener']=status
        if identity is None:return result
        with official_qt_adb() as (exe,stable):
            _mapped_image(identity[0],os.fstat(exe.fileno()),deadline)
            stable()
            end,_id=_listener(deadline)
            if (end,_id)!=(status,identity):
                result['listener']='changed_or_incomplete'
            else:result['image']='qt_3_3_3_adb_vnode_observed'
    except subprocess.TimeoutExpired:
        result['listener']='timeout_or_incomplete'
    except (ValueError,OSError,subprocess.SubprocessError):
        if result['listener']=='unsupported':result['listener']='unreadable'
    return result
