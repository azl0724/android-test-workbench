"""Attended-only, single-use shell-v2 stream on the still-selected socket."""
import re
import select
import socket
import struct

from .guest_baseline import _recv, _remaining
from .identity_observation import ReadBinding,validate_binding,MissingLauncherLabel
from .reader_config import PACKAGE


# No caller-supplied shell text. User 0 is a *restriction*, not an observation.
# Never request another user's package or infer a label from the package name.
_SCRIPT = """exec 2>/dev/null
set -o pipefail || exit 50
check_user(){ u=$(am get-current-user) && [ "$u" = 0 ]; }
version(){ dumpsys package com.pengyou.cloneapp 2>&1 | awk '
/DUMP[[:space:]]+TIMEOUT/ {bad=1}
/^Packages:/ {p=1;t=0;next}
/^[^[:space:]]/ {p=t=0}
p && /^  Package / {t=($2=="[com.pengyou.cloneapp]"); if(t) count++}
p && t && $1 ~ /^versionCode=/ {c++; code=$1}
p && t && /^[[:space:]]*versionName=/ {v++; sub(/^[[:space:]]*/,""); name=$0}
END {if(bad || count!=1 || c!=1 || v!=1 || code !~ /^versionCode=[0-9]+$/ ||
        name ~ /^versionName=[[:space:]]*(null)?[[:space:]]*$/ ||
        length(name)>268 || name ~ /[[:cntrl:]]/) exit 53; print code;print name}'; }
check_user || exit 51
before=$(version) || exit 53
entry=$(cmd package query-activities --user 0 -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -p com.pengyou.cloneapp | awk '
NR==1 {if ($0 !~ /^1 (activity|activities) found:$/) exit 52; ok=1}
/^[[:space:]]*ActivityInfo:/ {a=1; count++;next}
/^[[:space:]]*ApplicationInfo:/ {a=0}
a && $1 ~ /^name=/ {n++; name=$1; if(NF!=1 || name=="name=null") bad=1}
a && $1 ~ /^packageName=/ {p++; if(NF!=1 || $1!="packageName=com.pengyou.cloneapp") bad=1}
a && $1 ~ /^labelRes=/ {
 l++; if ($1 !~ /^labelRes=(0|0x[0-9a-fA-F]+)$/ || $2 !~ /^nonLocalizedLabel=/) bad=1
 literal=($1 ~ /^labelRes=(0|0x0+)$/)
 sub(/^[[:space:]]*labelRes=[^ ]+ nonLocalizedLabel=/,"")
 if(!match($0,/ icon=(0|0x[0-9a-fA-F]+)( (banner|logo)=(0|0x[0-9a-fA-F]+))*$/)) bad=1
 else {
   suffix=substr($0,RSTART+1); $0=substr($0,1,RSTART-1)
   nt=split(suffix,attrs," "); for(i=1;i<=nt;i++){
     split(attrs[i],kv,"="); if(seen[kv[1]]++) bad=1
   }
 }
 if(index($0," icon=")) bad=1
 if(literal && $0!="null" && length($0)>0) label=$0
}
END {if (!ok || count!=1 || n!=1 || p!=1 || l>1 || bad) exit 52
 print name; print "packageName=com.pengyou.cloneapp"; if(length(label)) print "label=" label}') || exit 52
after=$(version) || exit 53
[ "$before" = "$after" ] || exit 53
check_user || exit 51
printf '%s\\n' "$entry" --VERSION-- "$after" --END--"""
_SERVICE=('shell,v2,raw:'+_SCRIPT).encode('ascii')
_FRAME=f'{len(_SERVICE):04x}'.encode()+_SERVICE


def _parse(raw):
    def invalid():raise ValueError('identity_text_unconfirmed')
    rows=raw.decode('utf-8','strict').split('\n')
    if rows[-2:]!=['--END--',''] or rows.count('--VERSION--')!=1:invalid()
    split=rows.index('--VERSION--')
    def fields(lines,allowed):
        values={}
        for line in lines:
            key,sep,value=line.lstrip(' \t').partition('=')
            if not sep or key not in allowed or key in values or not value.isprintable():invalid()
            values[key]=value
        return values
    a=fields(rows[:split],{'name','packageName','label'})
    v=fields(rows[split+1:-2],{'versionCode','versionName'})
    if (a.get('packageName')!=PACKAGE or 'name' not in a
            or v.keys()!={'versionCode','versionName'}):invalid()
    code=re.fullmatch(r'([0-9]{1,19})',v['versionCode'])
    if not code:invalid()
    label=a.get('label')
    if a['name']=='null' or v['versionName'].strip()=='null' or label=='null':invalid()
    result=dict(package=PACKAGE,activity=a['name'],version_name=v['versionName'],version_code=int(code[1]))
    return dict(result,launcher_label=label) if label is not None else MissingLauncherLabel(**result)


class _Selected:
    def __init__(self,sock,binding,guard,deadline,owner):
        self.sock,self.value,self.guard,self.deadline=sock,validate_binding(binding),guard,deadline
        self.owner=owner
        self.send_phase='not_sent'
        self.used=self.closed=False

    def binding(self):
        if self.closed:raise ValueError('identity_binding_changed')
        (self.owner if self.used else self.guard)()
        if not self.used and select.select([self.sock],[],[],0)[0]:
            raise ValueError('identity_binding_changed')
        _remaining(self.deadline)
        return self.value

    def read_fixed_identity(self,expected,deadline,final_check):
        if self.used or deadline!=self.deadline or validate_binding(expected)!=self.binding():
            raise ValueError('identity_binding_changed')
        self.used=True
        self.sock.setblocking(False)
        final_check()
        self.guard()
        _remaining(deadline)
        self.send_phase='possibly_sent'
        if self.sock.send(_FRAME)!=len(_FRAME):raise ValueError('identity_reader_unconfirmed')
        self.send_phase='frame_sent'
        if _recv(self.sock,4,deadline)!=b'OKAY':raise ValueError('identity_reader_unconfirmed')
        out=bytearray()
        for _ in range(64):
            kind,n=struct.unpack('<BI',_recv(self.sock,5,deadline))
            if n>4096-len(out):break
            payload=_recv(self.sock,n,deadline)
            if kind==1:out.extend(payload)
            elif kind==2 and not n:continue
            elif kind==3 and payload==b'\0':
                self.sock.settimeout(_remaining(deadline))
                if self.sock.recv(1):break
                _remaining(deadline)
                return _parse(out)
            else:break
        raise ValueError('identity_reader_unconfirmed')


def open_attended(serial,resource,generation,stable,deadline):
    # Neither TCP send nor ADB smart-socket framing accepts a conditional
    # write tied to the local recovery inode and service-owner generation.
    # More before/after samples cannot serialize those revocations with send.
    raise ValueError('identity_atomic_dispatch_unavailable')
