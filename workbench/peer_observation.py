"""Only the three requests needed for a scoped package-element snapshot."""
import json
import re
import select
import struct
import threading

from .guest_baseline import _recv, _remaining, _service
from .peer_bridge import _DEVICE, _encode, _frame, _require, _unique
from .ui_elements import ELEMENT, FIELDS, decode_elements


# Same fixed package/user as station_deployment. No package/selector from
# the client enters shell text. Reduce on the Android side, not in a log.
TARGET = 'com.pengyou.cloneapp'
_FOCUS_FILTER = r'''
/^[[:space:]]*mCurrentFocus=/ {
    a++
    if ($1 ~ /^mCurrentFocus=Window\{[[:xdigit:]]+$/ && $2=="u0" &&
        $3 ~ /^com\.pengyou\.cloneapp\/[A-Za-z0-9_.$]+\}$/ && NF==3) x++
}
/^[[:space:]]*mFocusedApp=/ {
    b++
    if ($1 ~ /^mFocusedApp=ActivityRecord\{[[:xdigit:]]+$/ && $2=="u0" &&
        $3 ~ /^com\.pengyou\.cloneapp\/[A-Za-z0-9_.$]+$/) y++
}
END {if (a!=1 || b!=1 || x!=1 || y!=1) exit 1; print "match"}
'''
_FOCUS = ("shell,v2,raw:set -o pipefail || exit 50\n"
          "[ \"$(am get-current-user)\" = 0 ] || exit 51\n"
          "dumpsys window displays | awk '" + _FOCUS_FILTER + "' || exit 52\n"
          "[ \"$(am get-current-user)\" = 0 ] || exit 53")
_SETTINGS = {'settings': {'shouldUseCompactResponses': False,
             'elementResponseAttributes': ','.join('attribute/'+k for k in FIELDS)}}
_FIND = {'using':'-android uiautomator','value':f'new UiSelector().packageName("{TARGET}")'}
_COMMANDS = {
    'focus': ('GET','/appium/device/current_package',None),
    'settings': ('POST','/appium/settings',_SETTINGS),
    'inventory': ('POST','/elements',_FIND),
}


def _json(value):
    return json.dumps(value,separators=(',',':'),allow_nan=False).encode()


def _focus(sock, send, end):
    _service(sock,_FOCUS,end,send)
    out=bytearray()
    for _ in range(12):
        kind,n=struct.unpack('<BI',_recv(sock,5,end))
        if kind==3:
            _require(n==1 and _recv(sock,1,end)==b'\0' and out==b'match\n')
            sock.settimeout(_remaining(end))
            _require(not sock.recv(1))
            return TARGET
        _require(kind==1 and n<=6-len(out))
        out.extend(_recv(sock,n,end))
    raise ValueError('driver_peer_unverified')


def _uia(sock, send, end, sid, op):
    _,suffix,params=_COMMANDS[op]
    if op=='inventory':
        params=dict(strategy=params['using'],selector=params['value'],context='',multiple=True)
    request=_encode(f'POST /session/{sid}{suffix} HTTP/1.1'.encode(),_json(params),
                    b'Host: 127.0.0.1\r\n')
    _service(sock,_DEVICE,end,send)
    send(sock,request,end,http=True)
    status,_,body=_frame(sock,end)
    _require(re.fullmatch(rb'HTTP/1\.1 200 [ -~]*',status))
    data=json.loads(body.decode('utf-8'),object_pairs_hook=_unique)
    _require(type(data) is dict and set(data)=={'value'})
    value=data['value']
    if op=='settings':
        _require(value is None or value=={})
        return None
    decode_elements(value,TARGET,100)
    # Never echo incidental extension fields to Appium or the report.
    rows=[]
    for row in value:
        _require(row.get('ELEMENT',row[ELEMENT])==row[ELEMENT])
        rows.append({key:row[key] for key in (ELEMENT,*('attribute/'+f for f in FIELDS))})
    return rows


class Observations:
    def __init__(self, bridge, pipe):
        self.bridge,self.pipe=bridge,pipe
        self.focused=self.configured=self.failed=False

    def prepare(self, method, route, payload):
        b=self.bridge
        _require(threading.get_ident()==b.thread and b.phase=='opened' and b.outer_session
                 and not self.failed and b.owner.state=='started')
        for op,(verb,suffix,body) in _COMMANDS.items():
            if (method==verb and route==b.outer_session+suffix and
                    payload==(b'' if body is None else _json(body))):
                _require(op=='focus' or self.focused and (op=='inventory')==self.configured)
                return op
        raise ValueError('driver_observation_scope')

    def exchange(self, op, outer, nonce, limit):
        try:
            return self._exchange(op,outer,nonce,limit)
        except BaseException:
            # Stop this stream without consuming the independent DELETE pipes.
            self.failed=True
            self.pipe.close()
            raise

    def _exchange(self, op, outer, nonce, limit):
        b,pipe=self.bridge,self.pipe
        self.failed=True
        end=min(limit,b.end)
        sockets=[pipe,outer]
        _require(select.select(sockets,[],sockets,_remaining(end))==([pipe],[],[]))
        expected=_json([nonce,b.outer_session,op,outer.getsockname()[1],outer.getpeername()[1]])+b'\n'
        _require(_recv(pipe,len(expected),end)==expected)
        with b._transport(pipe,[outer],end,'started') as (sock,send,identity,commit):
            value=_focus(sock,send,end) if op=='focus' else _uia(sock,send,end,b.session,op)
            if op!='focus':
                identity()  # shell-v2 has already closed after its exit frame
        frame=_json([nonce,value])+b'\n'
        pipe.setblocking(False)
        with commit():
            _require(len(frame)<=65536 and pipe.send(frame)==len(frame))
        self.configured |= op=='settings'
        self.focused=op=='focus'
        self.failed=False
        # Pinned Appium formatResponseValue duplicates W3C element ids for
        # JSONWP. Only accept the exact same id, never a second observation.
        if op=='inventory':
            value=[dict(row,ELEMENT=row[ELEMENT]) for row in value]
        return {'value':value}
