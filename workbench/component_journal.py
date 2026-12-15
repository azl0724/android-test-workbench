"""Private component audit. A directory entry is a locator, never a write capability."""
import json
import os
import hashlib
import re
import secrets
import time
from dataclasses import dataclass

from .device_lease import LeaseBlocked


def _line(value):
    return json.dumps(value,ensure_ascii=True,sort_keys=True,separators=(',',':')).encode()+b'\n'


def _hash(data):return hashlib.sha256(data).hexdigest()


_STAGES=frozenset(('intent','lock_check','native_import','verifying_image','checking_listener',
    'watching_owner','opening_loopback','before_send','sending','awaiting_reply','verifying_reply',
    'selection_reply','selection_verified','console','initial_guard','native_call','native_wait_loop',
    'approval_callback_path','negative_callback_path','pre_send_guard','guest_send','guest_reply',
    'post_send_guard','publication_guard','native_poll_guard','native_poll_return','native_final_guard'))


_NATIVE=set(('can_enter can_return can_domain can_code evaluate_call evaluate_return '
             'reply_seen reply_at ok reply_domain reply_code wait_count wait_total wait_max '
             'guard_count guard_total guard_max signalled').split())
_PARTS={'before','after','console','peer','listener','image','deadline','codesign'}
_ERRORS={'TimeoutExpired','TimeoutError','ValueError','GuestBaselineError','OSError',
         'KeyboardInterrupt','CalledProcessError','LeaseBlocked','other'}


class _Trace:
    """Relative times only. Never include the selector, console, or ADB reply."""
    def __init__(self):
        self.start=time.monotonic_ns()
        self.events={'intent':0}
        self.last='intent'
        self.parts={}
        self.native=None
        self.error=None

    def __call__(self,name):
        if name in _STAGES:
            self.events[name]=(time.monotonic_ns()-self.start)//1000
            self.last=name

    def failure(self,source,exc):
        if self.error is None:
            if type(getattr(exc,'cmd',None)) is list and exc.cmd[:1]==['/usr/bin/codesign']:
                source='codesign'
            name=type(exc).__name__
            self.error=[source,name if name in _ERRORS else 'other']

    def measured(self,part,fn,*args):
        start=time.monotonic_ns()
        try:return fn(*args)
        except BaseException as exc:
            self.failure(part,exc)
            raise
        finally:
            elapsed=(time.monotonic_ns()-start)//1000
            n,total,peak=self.parts.get(part,(0,0,0))
            self.parts[part]=[n+1,total+elapsed,max(peak,elapsed)]

    def snapshot(self):
        return dict(stages_us=self.events.copy(),terminal_stage=self.last,parts_us=self.parts.copy(),
                    native_us=self.native,source_error=self.error,
                    elapsed_us=(time.monotonic_ns()-self.start)//1000,ui_display='unobserved')


def _valid_trace(value,extended=False):
    if extended:
        if type(value) is not dict:return False
        value=value.copy()
        if not {'parts_us','native_us','source_error'}<=value.keys():return False
        parts=value.pop('parts_us')
        native=value.pop('native_us')
        error=value.pop('source_error')
        if (type(parts) is not dict or not parts.keys()<=_PARTS or
                any(type(row) is not list or len(row)!=3 or
                    any(type(x) is not int or x<0 for x in row) for row in parts.values())):return False
        if native is not None and (type(native) is not dict or native.keys()!=_NATIVE or
                any(type(x) is not int for x in native.values())):return False
        if error is not None and (type(error) is not list or len(error)!=2 or
                not all(type(x) is str for x in error) or error[0] not in _PARTS|_STAGES
                or error[1] not in _ERRORS):return False
    if (type(value) is not dict or set(value)!={'stages_us','elapsed_us','terminal_stage','ui_display'}
            or value['ui_display']!='unobserved' or type(value['elapsed_us']) is not int
            or type(value['terminal_stage']) is not str):
        return False
    marks=value['stages_us']
    return (type(marks) is dict and marks.keys()<=_STAGES and marks.get('intent')==0
            and value['terminal_stage'] in marks and
            all(type(v) is int and 0<=v<=value['elapsed_us'] for v in marks.values()))


@dataclass(frozen=True)
class ComponentDecision:
    outcome: dict
    receipt: bytes


def interpret(raw,receipt=None):
    """Interpret private journal bytes and the original CLI receipt. No I/O.

    A journal alone can report uncertainty/failure, never a positive result.
    Receipt is result evidence from the trusted caller, not authorization.
    """
    phases=('not_sent','possibly_sent','committed_unconfirmed')
    phase='possibly_sent'
    def no(reason):return dict(status='unconfirmed',send_phase=phase,reason=reason)
    if type(receipt) is bytes and len(receipt)<=4096:
        try:
            parsed=json.loads(receipt)
            receipt=parsed if _line(parsed)==receipt else None
        except (UnicodeError,ValueError,RecursionError):receipt=None
    else:receipt=None
    if type(raw) is not bytes or len(raw)>16384:return no('component_audit_unverified')
    rows=[]
    for line in raw.split(b'\n')[:-1]:
        try:r=json.loads(line)
        except (UnicodeError,ValueError,RecursionError):break
        if type(r) is not dict or _line(r)!=line+b'\n':break
        rows.append(r)
    if not rows or rows[0].get('schema')!='workbench-component-journal/2' or rows[0].get('event')!='intent':
        return no('component_audit_unverified')
    header=_hash(_line(rows[0]))
    events=[r.get('event') for r in rows]
    if events[1:2]==['received']:phase='committed_unconfirmed'
    def negative(v):
        return (type(v) is dict and set(v)=={'status','reason','send_phase'}
                and v['status']=='unconfirmed' and v['send_phase'] in phases and type(v['reason']) is str)
    extended=type(receipt) is dict and receipt.get('schema')=='workbench-component-receipt/3'
    timed=extended or type(receipt) is dict and receipt.get('schema')=='workbench-component-receipt/2'
    bound=(type(receipt) is dict and (_valid_trace(receipt.get('timing'),extended) if timed
           else receipt.get('schema')=='workbench-component-receipt/1')
           and receipt.get('intent_sha256')==header)
    if bound and negative(receipt.get('failure')):return dict(receipt['failure'])
    exact=raw==b''.join(_line(r) for r in rows)
    if exact and events[-1]=='final' and negative(rows[-1].get('launcher_component_query')):
        return dict(rows[-1]['launcher_component_query'])
    if (exact and events==['intent','received','candidate'] and bound
            and rows[1]=={'event':'received','send_phase':'committed_unconfirmed'}
            and set(receipt)=={'schema','intent_sha256','nonce','component'}|({'timing'} if timed else set())
            and type(receipt['nonce']) is str and re.fullmatch('[a-f0-9]{64}',receipt['nonce'])
            and type(receipt['component']) is str
            and re.fullmatch(r'com\.pengyou\.cloneapp/\.?[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*',receipt['component'])
            and rows[-1]=={'event':'candidate','commitment':_hash(_line(receipt))}):
        return dict(status='observed',send_phase='confirmed',fields={'launcher_component':receipt['component']})
    return no('component_audit_unverified')


def observe(lease,directory,name,opened,defer,serial,stable,record,*,read_end=None):
    from .component_commit import observe_and_publish,_InvalidPublication
    # O_EXCL is the only namespace mutation. Never reopen, truncate, rename,
    # link, or unlink this name, even to recover from cancellation.
    fd=None
    opening=None
    phase='possibly_sent'
    known_failure=None
    trace=_Trace()
    def envelope(**fields):
        return dict(schema='workbench-component-receipt/3',intent_sha256=_hash(intent),
                    timing=trace.snapshot(),**fields)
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
        nonlocal opening,phase,known_failure
        success=value['status']=='observed'
        phase='committed_unconfirmed' if success else value['send_phase']
        opening=None
        if success:
            candidate=envelope(nonce=secrets.token_hex(32),component=value['fields']['launcher_component'])
            data=_line({'event':'candidate','commitment':_hash(_line(candidate))})
        else:
            known_failure=dict(value)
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
            # Even a complete candidate is not a result. Only an interrupted
            # failure record needs a read-back to avoid a duplicate append.
            if success:raise _InvalidPublication from exc
            actual=b'' if offset is None else os.pread(fd,len(data)+1,offset)
            if actual==data:os.fsync(fd)
            elif actual:raise LeaseBlocked('component_audit_partial_terminal') from exc
            else:append(data)  # persist the prior failure; no device operation
        except LeaseBlocked as exc:
            if not success or str(exc)!='component_audit_detached':raise
            raise _InvalidPublication from exc
        if success:
            try:
                attached()
                last_check()
                guard()
            except (LeaseBlocked,KeyboardInterrupt) as exc:raise _InvalidPublication from exc
            opening=candidate
        else:attached()

    try:
        with defer():
            fd=opened(name,os.O_RDWR|os.O_APPEND|os.O_CREAT|os.O_EXCL,mode=0o600,dir_fd=directory)
            st=os.fstat(fd);lease.private(st)
            intent=_line({'schema':'workbench-component-journal/2','event':'intent',
                          'inode':[st.st_dev,st.st_ino],'send_phase':'possibly_sent',
                          'attempt':secrets.token_hex(16),'observation':record})
            append(intent)
            os.fsync(directory)
    except KeyboardInterrupt:
        if fd is None:raise
        failure={'status':'unconfirmed','reason':'component_cancelled','send_phase':'not_sent'}
        save(failure,lambda:None)
    else:
        try:
            limits={} if read_end is None else {'read_end':read_end}
            live=observe_and_publish(serial,lease.key,guard,save,stage=trace,**limits)
            if live.get('status')!='observed':opening=None
        except (OSError,ValueError,KeyboardInterrupt) as exc:
            opening=None
            why=('component_audit_detached' if str(exc)=='component_audit_detached' else
                 'component_cancelled' if isinstance(exc,KeyboardInterrupt) else 'component_audit_unverified')
            if known_failure is None:known_failure=dict(status='unconfirmed',reason=why,send_phase=phase)
    receipt=opening or envelope(
                            failure=known_failure or dict(status='unconfirmed',reason='component_audit_unverified',send_phase=phase))
    wire=_line(receipt)
    try:
        size=os.fstat(fd).st_size
        raw=os.pread(fd,16385,0)
        if size>16384 or len(raw)!=size or os.fstat(fd).st_size!=size:
            raise ValueError('component_audit_unverified')
        outcome=interpret(raw,wire)
        if outcome['status']=='observed':
            guard()
            return ComponentDecision(outcome,wire)
        # A malformed/unreadable journal is never positive. Do not replace
        # independent live evidence of zero sends or a completed frame with
        # the offline reader's fallback for an unrecognizable intent.
        if outcome['reason']=='component_audit_unverified':
            outcome=known_failure or dict(status='unconfirmed',send_phase=phase,reason=outcome['reason'])
    except (OSError,ValueError,KeyboardInterrupt) as exc:
        outcome=known_failure or dict(status='unconfirmed',send_phase=phase,reason=(
            'component_audit_detached' if str(exc)=='component_audit_detached' else
            'component_cancelled' if isinstance(exc,KeyboardInterrupt) else 'component_audit_unverified'))
    receipt=envelope(failure=outcome)
    wire=_line(receipt)
    # A negative receipt binds to our original durable intent even when
    # re-reading the file failed. Use the same interpreter on the final bytes.
    return ComponentDecision(interpret(intent,wire),wire)
