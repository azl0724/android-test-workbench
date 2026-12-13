"""Passive Darwin host snapshot. Never connects to the listener or starts adb."""
import os
import subprocess
import sys
import time


def _listener(deadline, *, port=5037):
    if port not in (5037,4723):
        raise ValueError('unsupported recovery listener')
    left=deadline-time.monotonic()
    if left<=0:return 'timeout',None
    result=subprocess.run(['/usr/sbin/lsof','-nP','-a','-i4TCP:'+str(port),'-sTCP:LISTEN','-Fpufn'],
                          capture_output=True,timeout=left,env={'LC_ALL':'C'})
    if time.monotonic()>=deadline:return 'timeout',None
    if result.stderr:return 'incomplete',None
    if result.returncode==1 and not result.stdout:return 'not_visible',None
    if result.returncode!=0:return 'unreadable',None
    if not result.stdout.endswith(b'\n'):return 'incomplete',None
    pid=uid=fd=None
    named=False
    rows=[]
    for line in result.stdout.splitlines():
        if line.startswith(b'p'):
            if not line[1:].isdigit() or (pid is not None and not named):return 'incomplete',None
            pid=int(line[1:]);uid=fd=None
            named=False
        elif line.startswith(b'u'):
            if pid is None or uid is not None or not line[1:].isdigit():return 'incomplete',None
            uid=int(line[1:])
        elif line.startswith(b'f'):
            if uid is None or not line[1:]:return 'incomplete',None
            if fd is not None and not named:return 'incomplete',None
            fd=line[1:];named=False
        elif line.startswith(b'n'):
            if not fd or named or not line[1:]:return 'incomplete',None
            named=True
            rows.append((pid,uid,fd,line[1:]))
        else:return 'incomplete',None
    if time.monotonic()>=deadline:return 'timeout',None
    if not named:return 'incomplete',None
    if len(rows)!=1:return 'incomplete',None
    pid,uid,fd,address=rows[0]
    if address!=f'127.0.0.1:{port}'.encode() or uid!=os.getuid() or not fd or not pid or pid<=0:
        return 'visible_unattributed',None
    return 'loopback_visible',(pid,uid,fd)


def automation_listener_snapshot():
    """One host-only sample at the default IPv4 endpoint, not a session census.

    No connection, PID publication, ownership claim or cleanup. Neither an
    invisible socket nor a same-user listener proves anything on the handset.
    """
    if sys.platform!='darwin':
        return 'unsupported'
    try:
        status,_=_listener(time.monotonic()+2,port=4723)
    except (OSError,ValueError,subprocess.SubprocessError):
        return 'unreadable'
    return status


def _image_argv(pid):
    # The installed module path is absolute. No filesystem resolution under flock.
    if not os.path.isabs(__file__):raise ValueError('image_worker_location')
    return [sys.executable,'-I','-S',os.path.join(os.path.dirname(__file__),'_darwin_image_worker.py'),str(pid)]


def _process_image(pid,deadline):
    """The potentially blocking kernel call never inherits the recovery flock."""
    import threading
    if time.monotonic()>=deadline:raise TimeoutError
    argv=_image_argv(pid)
    if time.monotonic()>=deadline:raise TimeoutError
    child=subprocess.Popen(argv,
                           close_fds=True,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL,env={})
    try:
        out,_=child.communicate(timeout=max(0,deadline-time.monotonic()))
        if time.monotonic()>=deadline:raise TimeoutError
        if child.returncode==0 and 0<len(out)<4096 and out.startswith(b'/') and b'\0' not in out:
            return os.fsdecode(out)
        return None
    finally:
        child.stdout.close()
        if child.poll() is None:
            try:child.kill()
            finally:
                # No late data channel; this waiter owns only the child, never
                # the recovery lock. On parent exit the OS adopts/reaps it.
                if child.poll() is None:
                    threading.Thread(target=child.wait,name='workbench-image-reaper',daemon=True).start()


def _parse_start(raw):
    import datetime
    import re
    days='Mon Tue Wed Thu Fri Sat Sun'.split()
    months='Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()
    # Darwin ps right-pads the fixed-width field with ASCII spaces.
    m=re.fullmatch(rb'([A-Za-z]{3}) ([A-Za-z]{3}) ( [1-9]|[0-3][0-9]) ([0-2][0-9]):([0-5][0-9]):([0-5][0-9]) ([0-9]{4}) *\n',raw)
    if not m:raise ValueError('process_start_invalid')
    day,month,d,h,minute,sec,y=m.groups()
    dt=datetime.datetime(int(y),months.index(month.decode())+1,int(d),int(h),int(minute),int(sec),
                         tzinfo=datetime.timezone.utc)
    if days[dt.weekday()]!=day.decode():raise ValueError('process_start_invalid')
    return dt.isoformat()


def automation_process_snapshot():
    """Host-only diagnostic; a process/argument match is not task ownership."""
    import select
    import re
    from contextlib import closing
    if sys.platform!='darwin':return {'status':'unsupported'}
    deadline=time.monotonic()+4
    try:
        status,owner=_listener(deadline,port=4723)
        if status!='loopback_visible':return {'status':status}
        pid=owner[0]
        def column(field):
            left=deadline-time.monotonic()
            if left<=0:raise TimeoutError
            p=subprocess.run(['/bin/ps','-ww','-p',str(pid),'-o',field+'='],
                             env={'LC_ALL':'C','TZ':'UTC'},capture_output=True,timeout=left)
            if p.returncode or p.stderr or not p.stdout.endswith(b'\n'):
                raise ValueError('process_unobserved')
            return p.stdout
        with closing(select.kqueue()) as events:
            events.control([select.kevent(pid,filter=select.KQ_FILTER_PROC,flags=select.KQ_EV_ADD,
                           fflags=select.KQ_NOTE_EXEC|select.KQ_NOTE_EXIT)],0,0)
            if _listener(deadline,port=4723)!=(status,owner):return {'status':'changed'}
            image=_process_image(pid,deadline)
            start=_parse_start(column('lstart'))
            # ps renders argv as text. Classify the displayed position, not an
            # authenticated argv boundary or proof of the loaded script.
            args=column('args').decode('utf-8',errors='strict')
            if (len(args.splitlines())!=1 or not args[:-1].strip()
                    or any(not ch.isprintable() and ch!='\t' for ch in args[:-1])):
                raise ValueError('process_arguments_invalid')
            entry=r'/[^\s]*/node_modules/(?:\.bin/appium|appium/(?:build/lib/main|index)\.js)'
            mention=bool(re.search(entry+r'(?=\s|$)',args))
            first=(image is not None and os.path.basename(image)=='node' and
                   re.fullmatch(r'(?:/[^\s]*/)?node[ \t]+'+entry+r'(?:[ \t]+[^\r\n]*)?\n',args))
            hint='entry_position_in_ps' if first else 'argument_mention' if mention else 'not_seen'
            if (_listener(deadline,port=4723)!=(status,owner) or events.control(None,1,0)
                    or time.monotonic()>=deadline):return {'status':'changed_or_late'}
            return dict(status='observed',pid=pid,process_image=image,
                        image_source='proc_pidpath' if image else 'unknown',start_utc=start,
                        appium_evidence=hint,task_owner='unknown')
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        return dict(status='unobserved',error=type(exc).__name__)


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
