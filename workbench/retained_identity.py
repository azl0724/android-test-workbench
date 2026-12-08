"""Attended-only, single-use shell-v2 stream on the still-selected socket."""
from contextlib import contextmanager
import hashlib
import re
import secrets
import select
import socket
import struct

from .guest_baseline import _recv, _remaining
from .identity_observation import ReadBinding,validate_binding
from .reader_config import PACKAGE
from .transport_selection import retained_selection


# No caller-supplied shell text. User 0 is a *restriction*, not an observation.
# Never request another user's package or infer a label from the package name.
_SCRIPT = """[ "$(am get-current-user)" = 0 ] || exit 51
cmd package resolve-activity --user 0 -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -p com.pengyou.cloneapp | awk '
/^[[:space:]]*ActivityInfo:/ {a=1;next}
/^[[:space:]]*ApplicationInfo:/ {a=0}
a && /^[[:space:]]*(name|packageName|labelRes)=/ {print}'
echo --VERSION--
dumpsys package com.pengyou.cloneapp | awk '
/^Packages:/ {p=1;next}
/^[^[:space:]]/ {p=0}
p && /^[[:space:]]*(versionName|versionCode)=/ {print}'
[ "$(am get-current-user)" = 0 ]"""
_SERVICE=('shell,v2,raw:'+_SCRIPT).encode('ascii')
_FRAME=f'{len(_SERVICE):04x}'.encode()+_SERVICE


def _parse(raw):
    activity,sep,version=raw.decode('utf-8','strict').partition('--VERSION--\n')
    def one(pattern,text):
        values=re.findall(pattern,text,re.M)
        if len(values)!=1:raise ValueError('identity_text_unconfirmed')
        return values[0]
    if not sep:raise ValueError('identity_text_unconfirmed')
    package=one(r'^\s*packageName=(\S+)\s*$',activity)
    label=one(r'^\s*labelRes=(?:0|0x0+) nonLocalizedLabel=(.+?) icon=\S+.*$',activity)
    if label=='null':raise ValueError('identity_text_unconfirmed')
    return dict(package=package,activity=one(r'^\s*name=(\S+)\s*$',activity),
                launcher_label=label,version_code=int(one(r'^\s*versionCode=(\d+)\b.*$',version)),
                version_name=one(r'^\s*versionName=([^\r\n]+)$',version))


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
            elif kind==3 and payload==b'\0':return _parse(out)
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
