"""An attended host observation; never a helper lifecycle or cleanup receipt."""
from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
import struct
import sys
import time

from .component_commit import _Attempt, _FAIL, _reason
from .guest_baseline import _recv, _remaining
from .transport_selection import retained_selection

# Fixed wire contract. Never send a caller-supplied name or return pidof output.
NAMES=('io.appium.uiautomator2.server','io.appium.uiautomator2.server.test','io.appium.settings')
_COMMAND=r"""exec 2>/dev/null
set -o pipefail || exit 52
current(){
    u=$( { n=$(am get-current-user 2>&1 >&3 3>&- | wc -c) && [ "$n" -eq 0 ]; } 3>&1 | base64) &&
        [ "$u" = MAo= ]
}
current || exit 51
bits=
for name in io.appium.uiautomator2.server io.appium.uiautomator2.server.test io.appium.settings; do
    # Report a positive signal only on a successful, complete, numeric reply.
    # No-match, inaccessible process, missing command and other failures are unknown.
    s=$( { n=$(pidof "$name" 2>&1 >&3 3>&- | wc -c) && [ "$n" -eq 0 ]; } 3>&1 | base64) &&
        p=$(printf '%s' "$s" | base64 -d) &&
        [ -n "$p" ] && [ "${#p}" -le 128 ] &&
        [ "$(printf '%s\n' "$p" | base64)" = "$s" ] &&
        printf '%s\n' "$p" | grep -Eq '^[1-9][0-9]*( [1-9][0-9]*)*$' &&
        case "$p" in *[!0-9\ ]*) false;; *) true;; esac &&
        bits=${bits}P || bits=${bits}U
done
current || exit 51
printf '%s\n' "$bits"
"""
_SERVICE=('shell,v2,raw:'+_COMMAND).encode('ascii')


def _signals(sock,deadline):
    if _recv(sock,4,deadline)!=b'OKAY':raise ValueError('helper_service_failure')
    out=b''
    for _ in range(16):
        kind,n=struct.unpack('<BI',_recv(sock,5,deadline))
        if kind==1 and 0<n<=4-len(out):out+=_recv(sock,n,deadline)
        elif kind==2 and n==0:continue
        elif kind==3 and n==1:
            rc=_recv(sock,1,deadline)
            if rc==bytes([51]):raise ValueError('component_wrong_user')
            if rc!=b'\0' or not re.fullmatch(b'[PU]{3}\n',out):break
            sock.settimeout(_remaining(deadline))
            if sock.recv(1):break
            return dict(zip(NAMES,('pid_signal' if b==80 else 'unknown' for b in out[:3])))
        else:break
    raise ValueError('helper_invalid_reply')


class _HelperAttempt(_Attempt):
    _frame=f'{len(_SERVICE):04x}'.encode()+_SERVICE
    _read_result=staticmethod(_signals)


def observe(serial,resource,stable):
    """Publish a single private diagnostic line while still holding the flock.

    Require a fresh, owner-only output FD; no replace, cleanup or path reopen.
    A failed/partial line is not evidence. No automatic retry at any stage.
    """
    if (type(serial)!=str or not re.fullmatch(r'[A-Za-z0-9_.:\[\]-]{1,128}',serial)
            or hashlib.sha256(serial.encode()).hexdigest()!=resource):
        return 'helper_resource_mismatch'
    attempt=None
    try:
        fd=sys.stdout.fileno()
        def output_ready():
            s=os.fstat(fd)
            if (fcntl.fcntl(fd,fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY
                    or not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or s.st_mode & 0o077
                    or s.st_size or s.st_nlink!=1 or os.lseek(fd,0,os.SEEK_CUR)!=0):
                raise ValueError('helper_private_output_required')
        output_ready()
        from . import _mac_attended as native
        if not callable(getattr(native,'perform_helpers',None)):return 'helper_native_unavailable:not_sent'
        with ExitStack() as scope:
            deadline=time.monotonic()+25
            stable()
            sock,reply,guard,owner=scope.enter_context(retained_selection(serial,stable,lambda _:None,deadline))
            if reply.get('reply')!='OKAY':return 'helper_transport_unverified:not_sent'
            attempt=_HelperAttempt(serial,sock,reply.get('transport_id'),guard,owner,native.console_session,deadline)
            scope.callback(attempt.cancel)
            attempt.pending()
            native.perform_helpers(attempt)
            with attempt.lock:
                attempt.validate_publication()
                positive=sum(signal=='pid_signal' for signal in attempt.value.values())
                unknown=len(NAMES)-positive
                data=(json.dumps(dict(schema='helper-signals/2',kind='candidate',attempt=secrets.token_hex(16),
                                      positive_count=positive,unknown_count=unknown,signals=attempt.value,
                                      ownership='unknown',quarantine='retained'),sort_keys=True)+'\n').encode()
                terminal=(f'helper_signals_observed positive={positive} unknown={unknown} '
                          f'candidate_sha256={hashlib.sha256(data).hexdigest()}')
                output_ready()
                attempt.validate_publication()
                if os.write(fd,data)!=len(data):raise OSError('short output')
                os.fsync(fd)
                # The synced bytes are only a candidate. Release the matching
                # terminal decision only after the original bindings survive I/O.
                attempt.validate_publication()
                return terminal
    except (ImportError,*_FAIL) as exc:
        why=str(exc) if str(exc) in {'helper_private_output_required','helper_service_failure',
                                     'helper_invalid_reply'} else _reason(exc)
        return why+':'+(attempt.phase if attempt else 'not_sent')
