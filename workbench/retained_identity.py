"""Attended-only, single-use shell-v2 stream on the still-selected socket."""
from contextlib import contextmanager
import hashlib
import re
import secrets
import select
import socket
import struct

from .guest_baseline import _recv, _remaining
from .identity_observation import ReadBinding,validate_binding,MissingLauncherLabel
from .reader_config import PACKAGE
from .transport_selection import retained_selection


# No caller-supplied shell text. User 0 is a *restriction*, not an observation.
# Never request another user's package or infer a label from the package name.
_SCRIPT = """set -o pipefail || exit 50
check_user(){ u=$(am get-current-user) && [ "$u" = 0 ]; }
check_user || exit 51
cmd package query-activities --user 0 -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -p com.pengyou.cloneapp | awk '
NR==1 {if ($0 !~ /^1 (activity|activities) found:$/) exit 52; ok=1}
/^[[:space:]]*ActivityInfo:/ {a=1; count++;next}
/^[[:space:]]*ApplicationInfo:/ {a=0}
a && /^[[:space:]]*(name|packageName|labelRes)=/ {print}
END {if (!ok || count!=1) exit 52}' || exit 52
echo --VERSION--
dumpsys package com.pengyou.cloneapp | awk '
/^Packages:/ {p=1;t=0;next}
/^[^[:space:]]/ {p=t=0}
p && /^  Package / {t=($2=="[com.pengyou.cloneapp]"); if(t) count++}
p && t && /^[[:space:]]*(versionName|versionCode)=/ {print}
END {if(count!=1) exit 53}' || exit 53
check_user || exit 51
echo --END--"""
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
    a=fields(rows[:split],{'name','packageName','labelRes'})
    v=fields(rows[split+1:-2],{'versionCode','versionName'})
    if (a.get('packageName')!=PACKAGE or 'name' not in a
            or v.keys()!={'versionCode','versionName'}):invalid()
    code=re.fullmatch(r'([0-9]{1,19})(?: minSdk=[0-9]+ targetSdk=[0-9]+)?',v['versionCode'])
    if not code:invalid()
    label=None
    if 'labelRes' in a:
        m=re.fullmatch(r'(0x[0-9a-fA-F]{1,8}|0) nonLocalizedLabel=(.*?) icon=(?:0x[0-9a-fA-F]{1,8}|0)',a['labelRes'])
        if not m or ' icon=' in m[2]:invalid()
        if int(m[1],16)==0 and m[2].strip() and m[2]!='null':label=m[2]
    result=dict(package=PACKAGE,activity=a['name'],version_name=v['versionName'],version_code=int(code[1]))
    return dict(result,launcher_label=label) if label is not None else MissingLauncherLabel(**result)


class _Selected:
    def __init__(self,sock,binding,guard,deadline,owner):
        self.sock,self.value,self.guard,self.deadline=sock,validate_binding(binding),guard,deadline
        self.owner=owner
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
        _remaining(deadline)
        if self.sock.send(_FRAME)!=len(_FRAME):raise ValueError('identity_reader_unconfirmed')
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


@contextmanager
def open_attended(serial,resource,generation,stable,deadline):
    if (not re.fullmatch(r'[A-Za-z0-9_.:\[\]-]{1,128}',serial)
            or hashlib.sha256(serial.encode('ascii')).hexdigest()!=resource):
        raise ValueError('identity_handoff_mismatch')
    with retained_selection(serial,stable,lambda _:None,deadline) as (sock,reply,guard,owner):
        if reply['reply']!='OKAY':raise ValueError('identity_binding_changed')
        binding=ReadBinding(resource,generation,secrets.token_hex(32),reply['transport_id'],0)
        channel=_Selected(sock,binding,guard,deadline,owner)
        try:yield channel
        finally:channel.closed=True
