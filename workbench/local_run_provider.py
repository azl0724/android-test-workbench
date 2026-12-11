"""One product-owned coordinator per attempt, no listener or caller-supplied FD.

The private socketpair authenticates the in-process peer by construction, not
the resource. Only an independently enrolled station may supply device facts.
The worker has no arbitrary shell, URL, PID, stop or device command operation.
"""
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
import select
import socket
import struct
import threading
import time

from .guest_baseline import _remaining, _recv
from .run_provider_channel import RunProviderChannel
from .ui_profile import owned_adb_options


def _installed_station():
    # No independent helper owner / Android lifecycle source enrolled in this
    # distribution. LA nominates a resource, not the provenance of installed APKs.
    return None


def _require(ok):
    if not ok:
        raise ValueError('driver_local_coordinator_binding')


@dataclass(frozen=True, slots=True)
class Preparation:
    station: object
    resource: str
    grant: str
    process: int
    thread: int
    consumed: threading.Lock = field(default_factory=threading.Lock,repr=False,compare=False)


def prepare(profile):
    station = _installed_station()
    if station is None or profile.get('package') != 'com.pengyou.cloneapp':
        raise ValueError('helper_live_verifier_unavailable: no session created')
    resource = hashlib.sha256(profile['serial'].encode()).hexdigest()
    # Both values must come from outside the invocation. Never register a
    # station, populate its inventory or choose a trust root from a profile.
    _require(station.resource == resource and station.grant == profile.get('authorization_ref')
             and type(station.grant) is str and station.grant.strip())
    return Preparation(station,resource,station.grant,os.getpid(),threading.get_ident())


class Coordinator:
    def __init__(self, plan, lease, end):
        self.plan, self.lease, self.end = plan, lease, end
        self.key = lease.verification_key
        self.state = 'new'
        self.selected = None
        self.ticket = None
        self.used_nonce = None
        self.stable()

    def stable(self):
        _remaining(self.end)
        _require(os.getpid()==self.plan.process and self.key and self.lease.acquired
                 and not self.lease.finished and self.lease.verification_key==self.key
                 and self.lease.key==self.plan.resource==self.plan.station.resource
                 and self.plan.station.grant==self.plan.grant)

    def attach(self, endpoint, sock, tid):
        self.stable()
        _require(self.state=='ready' and self.selected is None and
                 threading.get_ident()==self.plan.thread and type(tid) is int and 0<tid<2**64)
        owned_adb_options(endpoint.address)
        _require(sock.getpeername()==endpoint.address)
        self.selected = endpoint, sock, tid

    def current(self):
        self.stable()
        endpoint, sock, tid = self.selected
        _require(self.ticket.current(endpoint, tid, self.end) is True)
        with endpoint.generation.sending(self.end):
            _require(sock.getpeername()==endpoint.address and
                     select.select([sock],[],[sock],0)==([],[],[]))
            self.stable()

    def request(self, op, fields):
        self.stable()
        _require(type(fields) is dict and (not fields or op in ('reserve','bind','helper_authority')))
        if op=='reserve':
            _require(self.state=='new' and fields==dict(resource=self.plan.resource,lease=self.key))
            self.ticket=self.plan.station.reserve(self.plan.resource,self.key,self.end)
            self.state='reserved'
        elif op=='ready':
            _require(self.state=='reserved' and self.ticket.ready(self.end) is True)
            self.state='ready'
        elif op=='bind':
            _require(self.state=='ready' and self.selected is not None)
            endpoint,sock,tid=self.selected
            _require(type(fields.get('transport')) is int and fields==dict(
                transport=tid,local=list(sock.getsockname()),peer=list(endpoint.address)))
            _require(self.ticket.bind(endpoint,sock,tid,self.end) is True)
            self.current()
            self.state='bound'
        elif op=='unbind':
            _require(self.state in ('bound','before','after','started','terminal'))
            _require(self.ticket.unbind(self.end) is True)
            self.state='unbound'
        elif op=='release':
            _require(self.state in ('reserved','ready','unbound'))
            if self.ticket.release(self.end) is not True:
                self.state='denied'
                return False
            self.state='released'
        else:
            _require(self.state in ('bound','before','after','started','terminal'))
            self.current()
            if op=='check':
                return True
            if op=='helper_authority':
                _require(self.state in ('bound','before'))
                phase='before' if self.state=='bound' else 'after'
                endpoint,_,tid=self.selected
                nonce=fields.get('nonce')
                _require(type(nonce) is str and len(nonce)==64 and nonce!=self.used_nonce
                         and type(fields.get('user')) is int and fields==dict(
                             resource=self.plan.resource,lease=self.key,attempt='helper-live:'+self.key,
                             peer=list(endpoint.address),transport=str(tid),user=0,phase=phase,nonce=nonce))
                self.used_nonce=nonce
                # The station must obtain the actual installed set each time.
                # The pinned manifest and the other measurement are not inputs.
                components=self.ticket.installed(self.end)
                _require(type(components) is dict)
                answer=dict(scope=fields,authorization_ref=self.plan.grant,components=components)
                self.state=phase
            else:
                _require((self.state,op) in (('after','started'),('started','terminal')))
                # Do not tell the station the expected session, nonce or generation.
                answer=self.ticket.observe(op,self.end)
                _require(type(answer) is dict)
                self.state=op
            self.current()
            return answer
        self.stable()
        return True

    def serve(self, peer):
        with peer:
            try:
                seq=0
                while self.state not in ('released','denied'):
                    size,=struct.unpack('!I',_recv(peer,4,self.end))
                    _require(0<size<=16384)
                    frame=json.loads(_recv(peer,size,self.end))
                    seq+=1
                    _require(type(frame) is list and len(frame)==4 and type(frame[0]) is int
                             and frame[0]==seq and type(frame[1]) is str)
                    _,op,fields,limit=frame
                    _require(type(limit) in (float,int) and math.isfinite(limit))
                    session_end=self.end
                    self.end=min(session_end,limit)
                    try:
                        result=self.request(op,fields)
                    finally:
                        self.end=session_end
                    raw=json.dumps([seq,op,result],allow_nan=False,separators=(',',':')).encode()
                    _require(len(raw)<=16384)
                    peer.settimeout(_remaining(min(limit,session_end)))
                    peer.sendall(struct.pack('!I',len(raw))+raw)
            except Exception:
                # EOF, invalid state or failure: no reply and no retry.
                return
            finally:
                if self.ticket is not None and self.state!='released':
                    self.ticket.revoke()


@contextmanager
def serve_run(plan, lease, end):
    _require(type(plan) is Preparation and plan.thread==threading.get_ident())
    _require(plan.consumed.acquire(blocking=False))
    coordinator=Coordinator(plan,lease,end)
    local,peer=socket.socketpair()
    with local,peer:
        channel=RunProviderChannel(local)
        channel.coordinator=coordinator
        worker=threading.Thread(target=coordinator.serve,args=(peer,),daemon=True)
        worker.start()
        try:
            yield channel
        finally:
            local.close()
            worker.join(max(0,min(1,end-time.monotonic())))
            if worker.is_alive():
                raise ValueError('driver_local_coordinator_pending')
