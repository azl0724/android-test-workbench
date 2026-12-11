"""Scoped snapshot and a single authorized home navigation / back pair."""
import json
import re
import select
import threading
import time

from .guest_baseline import _recv, _remaining, _service
from .peer_bridge import _DEVICE, _confirmed_match, _encode, _frame, _require, _unique
from .ui_elements import ELEMENT, FIELDS, decode_elements, fingerprint, confirmed_non_toggle
from .station_deployment import _Deployment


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
    _confirmed_match(sock,end)
    return TARGET


def _uia(sock, send, end, sid, op, delivery=None):
    if op.startswith('tap:'):
        element=op[4:]
        _require(re.fullmatch('[A-Za-z0-9_-]{1,128}',element))
        suffix,params=f'/element/{element}/click',{'element':element}
    elif op=='back':
        suffix,params='/back',{}
    else:
        _,suffix,params=_COMMANDS[op]
    if op=='inventory':
        params=dict(strategy=params['using'],selector=params['value'],context='',multiple=True)
    request=_encode(f'POST /session/{sid}{suffix} HTTP/1.1'.encode(),_json(params),
                    b'Host: 127.0.0.1\r\n')
    _service(sock,_DEVICE,end,send)
    send(sock,request,end,http=True)
    # The guarded transport returns only after a full nonblocking write.
    # This is not a peer acknowledgement or proof of Android execution.
    if delivery is not None and (op=='back' or op.startswith('tap:')):
        delivery['downstream_write']='complete'
    status,_,body=_frame(sock,end)
    _require(re.fullmatch(rb'HTTP/1\.1 200 [ -~]*',status))
    data=json.loads(body.decode('utf-8'),object_pairs_hook=_unique)
    _require(type(data) is dict and set(data)=={'value'})
    value=data['value']
    if op=='back' or op.startswith('tap:'):
        _require(value is None)
        _remaining(end)
        if delivery is not None:
            delivery['inner_acknowledged']=True
        return None
    if op=='settings':
        _require(value is None or value=={})
        return None
    decode_elements(value,TARGET,100)
    # Never echo incidental extension fields to Appium or the report.
    rows=[]
    for row in value:
        _require(row.get('ELEMENT',row[ELEMENT])==row[ELEMENT])
        rows.append({key:row.get(key) for key in (ELEMENT,*('attribute/'+f for f in FIELDS))})
    return rows


class Observations:
    def __init__(self, bridge, pipe):
        self.bridge,self.pipe=bridge,pipe
        self.focused=self.configured=self.failed=False
        self.inventory=None
        self.source=None
        self.arrival=None
        self.drifted=False
        self.returned=False
        self.until=0.0

    def prepare(self, method, route, payload, category='observation'):
        b=self.bridge
        _require(threading.get_ident()==b.thread and b.phase=='opened' and b.outer_session
                 and not self.failed and b.owner.state=='started')
        if category!='observation':
            _require(method=='POST' and payload==b'{}' and route.startswith(b.outer_session+'/'))
            return self._navigation(route[len(b.outer_session):],category)
        for op,(verb,suffix,body) in _COMMANDS.items():
            if (method==verb and route==b.outer_session+suffix and
                    payload==(b'' if body is None else _json(body))):
                _require(op=='focus' or self.focused and (op=='inventory')==self.configured)
                return op
        raise ValueError('driver_observation_scope')

    def _navigation(self,suffix,category):
        # The issuer had to sign the profile digest on this live lease.
        # Never derive grants from the request or a selector in the HTTP body.
        station=self.bridge.owner.plan.station
        _require(type(station) is _Deployment and station.navigation and self.configured
                 and self.inventory and self.focused and not self.returned and time.monotonic()<self.until)
        (field,value),allowed=station.navigation
        nodes=self.inventory
        home=sum(n[field]==value for _,n in nodes)
        page=fingerprint([n for _,n in nodes])
        if suffix=='/back':
            _require(category in ('user_action','recovery') and home==0
                     and self.source is not None and page!=self.source
                     and not self.drifted and self.arrival==page)
            return 'back'
        match=re.fullmatch(r'/element/([A-Za-z0-9_-]{1,128})/click',suffix)
        _require(match and category=='user_action' and home==1 and self.source is None)
        element=match[1]
        target=next((n for ref,n in nodes if ref==element),None)
        _require(target and confirmed_non_toggle(target) and target.get('enabled') in (True,'true')
                 and target.get('clickable') in (True,'true'))
        _require(any(target[k]==v and sum(n[k]==v for _,n in nodes)==1 for k,v in allowed))
        return 'tap:'+element

    def exchange(self, op, outer, nonce, limit, delivery=None):
        try:
            return self._exchange(op,outer,nonce,limit,delivery)
        except BaseException:
            # Stop this stream without consuming the independent DELETE pipes.
            self.failed=True
            self.pipe.close()
            raise

    def _exchange(self, op, outer, nonce, limit, delivery):
        b,pipe=self.bridge,self.pipe
        self.failed=True
        end=min(limit,b.end)
        inventory_start=time.monotonic()
        sockets=[pipe,outer]
        _require(select.select(sockets,[],sockets,_remaining(end))==([pipe],[],[]))
        expected=_json([nonce,b.outer_session,op,outer.getsockname()[1],outer.getpeername()[1]])+b'\n'
        _require(_recv(pipe,len(expected),end)==expected)
        moving=op=='back' or op.startswith('tap:')
        if moving:
            if op.startswith('tap:'):
                _require(self._navigation('/element/'+op[4:]+'/click','user_action')==op)
            # Consume before the first possible downstream write. The final
            # guarded send also observes this earlier snapshot deadline.
            end=min(end,self.until)
            _remaining(end)
            self.until=0.0
            if op=='back':
                self.returned=True
            else:
                self.source=fingerprint([n for _,n in self.inventory])
            self.inventory=None
        with b._transport(pipe,[outer],end,'started',**({'nav_delivery':delivery} if moving and delivery is not None else {})) as (sock,send,identity,commit):
            value=_focus(sock,send,end) if op=='focus' else _uia(sock,send,end,b.session,op,delivery)
            if op!='focus':
                identity()  # shell-v2 has already closed after its exit frame
        frame=_json([nonce,value])+b'\n'
        pipe.setblocking(False)
        with commit():
            _require(len(frame)<=65536 and pipe.send(frame)==len(frame))
        self.configured |= op=='settings'
        self.focused=op=='focus'
        if self.focused and self.inventory and self.source and not self.returned:
            page=fingerprint([n for _,n in self.inventory])
            if self.arrival is None:
                self.arrival=page
            elif page!=self.arrival:
                self.drifted=True
        self.failed=False
        # Pinned Appium formatResponseValue duplicates W3C element ids for
        # JSONWP. Only accept the exact same id, never a second observation.
        if op=='inventory':
            self.inventory=decode_elements(value,TARGET,100)
            self.until=inventory_start+2
            value=[dict(row,ELEMENT=row[ELEMENT]) for row in value]
        return {'value':value}
