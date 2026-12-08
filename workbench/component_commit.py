"""One attended component read. The decision mutex is local, not an Android rollback."""
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import re
import select
import struct
import subprocess
import threading
import time

from .guest_baseline import _recv, _remaining
from .reader_config import PACKAGE
from .transport_selection import retained_selection


# MAo= encodes exactly b'0\n'. Shell substitution of the raw output would
# discard trailing newlines and make b'0' indistinguishable from b'0\n'.
_COMMAND = """exec 2>/dev/null
set -o pipefail || exit 52
current(){
    u=$( { n=$(am get-current-user 2>&1 >&3 3>&- | wc -c) && [ "$n" -eq 0 ]; } 3>&1 | base64) &&
        [ "$u" = MAo= ]
}
query(){
    { n=$(cmd package query-activities --components --user 0 -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -p com.pengyou.cloneapp 2>&1 >&3 3>&- | wc -c) || return 1
      [ "$n" -eq 0 ]
    } 3>&1
}
current || exit 51
raw=$(query | base64) || exit 52
[ "${#raw}" -le 1024 ] || exit 53
c=$(printf '%s' "$raw" | base64 -d) || exit 53
canonical=$(printf '%s\\n' "$c" | base64) || exit 53
[ "$raw" = "$canonical" ] || exit 53
case "$c" in com.pengyou.cloneapp/*) ;; *) exit 53;; esac
case "${c#*/}" in ''|*[!a-zA-Z0-9_.$]*) exit 53;; esac
current || exit 51
printf '%s\\n' "$c" """
_SERVICE=('shell,v2,raw:'+_COMMAND).encode('ascii')
_FRAME=f'{len(_SERVICE):04x}'.encode()+_SERVICE
_FAIL=(OSError,ValueError,subprocess.SubprocessError,KeyboardInterrupt)


def _result(sock,deadline):
    if _recv(sock,4,deadline)!=b'OKAY':raise ValueError('component_service_failure')
    out=bytearray()
    for _ in range(64):
        kind,n=struct.unpack('<BI',_recv(sock,5,deadline))
        if n>640-len(out):break
        payload=_recv(sock,n,deadline)
        if kind==1:out.extend(payload)
        elif kind==2 and not n:continue
        elif kind==3 and n==1:
            if payload==bytes([51]):raise ValueError('component_wrong_user')
            if payload!=b'\0':raise ValueError('component_no_verified_match')
            sock.settimeout(_remaining(deadline))
            if sock.recv(1):break
            match=re.fullmatch(re.escape(PACKAGE.encode())+
                 rb'/(\.?[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*)\n',out)
            if match and match[1]!=b'null':return out[:-1].decode('ascii')
            break
        else:break
    raise ValueError('component_invalid_reply')


@dataclass(frozen=True,slots=True)
class _Target:
    serial: str
    transport: int
    session: int
    deadline: float


class _Attempt:
    _frame=_FRAME
    _read_result=staticmethod(_result)
    def __init__(self,serial,sock,transport,guard,owner,console,deadline):
        if type(transport) is not int or not 0<transport<2**64:raise ValueError('component_binding')
        self.sock=sock
        self.guard,self.owner,self.console=guard,owner,console
        session=console()
        if type(session) is not int or session<0:raise ValueError('component_console')
        self.target=_Target(serial,transport,session,deadline)
        self.thread=threading.get_ident()
        self.lock=threading.RLock()
        self.used=self.cancelled=False
        self.phase='not_sent'
        self.value=None

    @property
    def serial(self):return self.target.serial

    @property
    def deadline(self):return self.target.deadline

    def cancel(self):
        with self.lock:
            self.cancelled=True
            self.value=None
            # Local disposal only. Do not claim a remote withdrawal.
            self.sock.close()

    def _check(self,pre):
        if self.thread!=threading.get_ident() or self.cancelled:raise ValueError('component_cancelled')
        (self.guard if pre else self.owner)()
        session=self.console()
        if type(session) is not int or session!=self.target.session:raise ValueError('component_console')
        (self.guard if pre else self.owner)()
        if pre and select.select([self.sock],[],[],0)[0]:raise ValueError('component_binding')
        if self.cancelled:raise ValueError('component_cancelled')
        _remaining(self.deadline)

    def pending(self):
        with self.lock:
            if self.used:raise ValueError('component_consumed')
            try:self._check(True)
            except _FAIL:
                self.cancel()
                raise

    def _consume(self):
        # LA approval is only an input. Local cancellation accepted first
        # wins; one nonblocking send is the only commit syscall.
        with self.lock:
            self.pending()
            if self.cancelled or self.used:raise ValueError('component_consumed')
            self.sock.setblocking(False)
            _remaining(self.deadline)
            self.used=True
            self.phase='possibly_sent'
            if self.sock.send(self._frame)!=len(self._frame):raise ValueError('component_short_write')
            self.phase='committed_unconfirmed'
        value=self._read_result(self.sock,self.deadline)
        with self.lock:
            self._check(False)
            self.value=value

    def validate_publication(self):
        self._check(False)
        if self.value is None:raise ValueError('component_no_verified_match')


class _InvalidPublication(Exception):pass
class _AuditError(Exception):pass


def _reason(exc):
    if isinstance(exc,(subprocess.TimeoutExpired,TimeoutError)) or str(exc)=='guest_read_deadline':
        return 'component_deadline'
    if isinstance(exc,KeyboardInterrupt):return 'component_cancelled'
    reason=str(exc)
    return reason if reason in {
        'component_service_failure','component_wrong_user','component_no_verified_match',
        'component_invalid_reply','component_binding','component_console','component_cancelled',
        'component_consumed','component_short_write','attended_not_authorized',
        'attended_console_changed','attended_console_unavailable','attended_policy_unavailable',
        'component_native_unavailable','guest_selection_peer_changed',
        'component_audit_detached'} else 'component_unconfirmed'


def observe_and_publish(serial,resource,stable,save):
    """save(record, last_check) checks immediately before exposing the audit."""
    attempt=None
    with ExitStack() as scope:
        try:
            if (type(serial) is not str or not re.fullmatch(r'[A-Za-z0-9_.:\[\]-]{1,128}',serial)
                    or hashlib.sha256(serial.encode()).hexdigest()!=resource):
                raise ValueError('component_binding')
            deadline=time.monotonic()+25
            stable()
            try:from . import _mac_attended as native
            except ImportError:raise ValueError('component_native_unavailable') from None
            if not all(callable(getattr(native,k,None)) for k in ('perform_component','console_session')):
                raise ValueError('component_native_unavailable')
            sock,reply,guard,owner=scope.enter_context(retained_selection(serial,stable,lambda _:None,deadline))
            if reply.get('reply')!='OKAY':raise ValueError('component_binding')
            attempt=_Attempt(serial,sock,reply.get('transport_id'),guard,owner,native.console_session,deadline)
            scope.callback(attempt.cancel)
            attempt.pending()
            native.perform_component(attempt)
            with attempt.lock:
                attempt.validate_publication()
                record={'status':'observed','send_phase':'confirmed',
                        'fields':{'launcher_component':attempt.value}}
                def last_check():
                    try:attempt.validate_publication()
                    except _FAIL as exc:raise _InvalidPublication from exc
                try:save(record,last_check)
                except _InvalidPublication:raise
                except BaseException as exc:raise _AuditError from exc
                return record
        except _AuditError as exc:raise exc.__cause__
        except (_InvalidPublication,*_FAIL) as exc:
            if isinstance(exc,_InvalidPublication):exc=exc.__cause__
            phase='not_sent' if attempt is None else attempt.phase
            failure={'status':'unconfirmed','send_phase':phase,'reason':_reason(exc)}
            if attempt is not None:attempt.cancel()
    save(failure,lambda:None)
    return failure
