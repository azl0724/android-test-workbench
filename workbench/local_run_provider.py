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

from .guest_baseline import ServiceGeneration, _remaining, _recv
from .run_provider_channel import RunProviderChannel
from .ui_profile import owned_adb_options


def _installed_station(profile):
    from .first_site import enabled, prepare_site
    if enabled():
        return prepare_site(profile)
    from .station_deployment import load
    return load(profile)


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
    station = _installed_station(profile)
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
        self.lifetime=end
        self.key = lease.verification_key
        self.state = 'new'
        self.selected = None
        self.ticket = None
        self.authority = None
        self.cleanup_error = None
        self.primary_error = None
        self.router = None
        self.used_nonce = None
        self.stable()

    def stable(self):
        _remaining(self.end)
        self.lease.check_station()
        _require(os.getpid()==self.plan.process and self.key and self.lease.acquired
                 and not self.lease.finished and self.lease.verification_key==self.key
                 and self.lease.key==self.plan.resource==self.plan.station.resource
                 and self.plan.station.grant==self.plan.grant)

    def attach(self, endpoint, sock, tid, verify_peer, *, startup_end=None):
        self.stable()
        _require(self.state=='ready' and self.selected is None and
                 threading.get_ident()==self.plan.thread and type(tid) is int and 0<tid<2**64)
        from .owned_adb import _Endpoint
        _require(callable(verify_peer))
        self.sealed = type(endpoint) is _Endpoint and endpoint.sealed is True
        if self.sealed:
            _require(sock.family==socket.AF_UNIX and endpoint.address[0]=='sealed-unix')
            verify_peer(self.end if startup_end is None else min(self.end,startup_end))
        else:
            owned_adb_options(endpoint.address)
            _require(sock.getpeername()==endpoint.address)
        self.verify_peer=verify_peer
        self.selected = endpoint, sock, tid

    def current(self):
        endpoint, _, _ = self.selected
        with endpoint.generation.sending(self.end):
            with self.permission(self.end):
                pass

    @contextmanager
    def permission(self, limit, *, binding=False):
        # Caller holds lease and endpoint generation. The station must revoke
        # this exact, independent generation before withdrawing the ticket.
        endpoint,sock,tid=self.selected
        _require(type(self.authority) is ServiceGeneration and
                 self.authority is not endpoint.generation)
        with self.authority.sending(limit):
            if binding or self.sealed:
                self.verify_peer(limit)
            if not binding:
                _require(self.state in ('bound','before','after','started','terminal')
                         and self.ticket.current(endpoint,tid,limit) is True)
            self.stable()
            _require(self.ticket.generation is self.authority and (self.sealed or sock.getpeername()==endpoint.address)
                     and select.select([sock],[],[sock],0)==([],[],[]))
            _remaining(limit)
            yield self.authority.check_live

    @contextmanager
    def commit(self, limit, *, binding=False):
        if self.selected is None:
            raise ValueError('driver_run_provider_closed')
        endpoint,_,_=self.selected
        with self.lease._claim_lock(limit,time.monotonic), endpoint.generation.sending(limit):
            with self.permission(limit,binding=binding):
                yield

    def request(self, op, fields):
        self.stable()
        _require(type(fields) is dict and (not fields or op in ('reserve','bind','helper_authority')))
        if op=='reserve':
            _require(self.state=='new' and fields==dict(resource=self.plan.resource,lease=self.key))
            self.state='reserving'
            from .first_site import Site
            from .station_deployment import CLEANUP_SECONDS
            lifetime=self.end
            if type(getattr(self.plan.station,'host',None)) is Site:
                # A shorter wire wait must not shrink the Observer cleanup
                # permit. Only the local Site enforces this exact split itself.
                _require(self.end in (self.lifetime,self.lifetime-CLEANUP_SECONDS))
                lifetime=self.lifetime
            self.ticket=self.plan.station.reserve(self.lease,lifetime)
            _require(self.ticket is not None)
            if type(getattr(self.plan.station,'host',None)) is Site:
                # The issued record stores integer nanoseconds. Never pass
                # a pre-encoding float beyond that bound to ready or release.
                self.lifetime=min(self.lifetime,self.ticket.raw.end)
            self.authority=self.ticket.generation
            _require(type(self.authority) is ServiceGeneration)
            self.state='reserved'
        elif op=='ready':
            _require(self.state=='reserved')
            with self.authority.sending(self.end):
                _require(self.ticket.ready(self.end) is True)
            self.state='ready'
        elif op=='bind':
            _require(self.state=='ready' and self.selected is not None)
            endpoint,sock,tid=self.selected
            _require(type(fields.get('transport')) is int and fields==dict(
                transport=tid,local=list(sock.getsockname()),peer=list(endpoint.address)))
            with self.commit(self.end,binding=True):
                _require(self.ticket.bind(endpoint,sock,tid,self.end) is True)
            self.state='bound'
            self.current()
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
                answer=(self.router.collect(op,self.end) if self.router is not None
                        else self.ticket.observe(op,self.end))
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
                        self.end=min(session_end,self.lifetime)
                    raw=json.dumps([seq,op,result],allow_nan=False,separators=(',',':')).encode()
                    _require(len(raw)<=16384)
                    deadline=min(limit,self.end)
                    wire=struct.pack('!I',len(raw))+raw
                    if op in ('bind','check','helper_authority','started','terminal'):
                        endpoint,_,_=self.selected
                        peer.setblocking(False)
                        with endpoint.generation.sending(deadline),self.permission(deadline) as live:
                            from .station_exchange import _BoundReservation
                            raw_ticket=getattr(self.ticket,'raw',None)
                            if type(raw_ticket) is _BoundReservation:
                                live()
                                raw_ticket.check_carrier(deadline)
                            _require(peer.send(wire)==len(wire))
                    else:
                        peer.settimeout(_remaining(deadline))
                        peer.sendall(wire)
            except BaseException as exc:
                self.primary_error=exc
                # EOF, invalid state or failure: no reply and no retry.
                return
            finally:
                try:
                    if self.ticket is not None and self.state!='released':
                        if type(self.authority) is ServiceGeneration:
                            self.authority.revoke()
                        from .station_runtime import IssuedTicket
                        if type(self.ticket) is IssuedTicket and self.ticket.observer_pending:
                            try:self.ticket.close_pending(self.end)
                            except BaseException:pass  # never skip the separate authority fence
                        _require(self.ticket.revoke() is True)
                    elif self.state=='reserving':
                        _require(self.plan.station.revoke_reservation(
                            self.plan.resource,self.key,self.end) is True)
                except BaseException as exc:
                    self.cleanup_error=type(exc).__name__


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
        primary=None
        try:
            yield channel
        except BaseException as exc:
            primary=exc
            raise
        finally:
            local.close()
            worker.join(max(0,min(1,end-time.monotonic())))
            pending=worker.is_alive()
            from .station_runtime import OwnedTicket
            error=primary
            if getattr(coordinator.ticket,'observer_receipt',None) in ('confirmed','unknown'):
                if error is not None:
                    error.driver_observer_receipt=coordinator.ticket.observer_receipt
                    if coordinator.primary_error is not None:
                        error.driver_provider_primary=type(coordinator.primary_error).__name__
            if isinstance(coordinator.ticket,OwnedTicket) and coordinator.ticket.cleanup_failure:
                detail=coordinator.ticket.cleanup_failure
                if error is None:error=ValueError(detail['reason'])
                error.driver_cleanup_errors=getattr(error,'driver_cleanup_errors',[])+[detail]
            if pending or coordinator.cleanup_error:
                reason='driver_local_coordinator_pending' if pending else 'driver_provider_revoke_unconfirmed'
                if error is None:error=ValueError(reason)
                error.driver_cleanup_errors=getattr(error,'driver_cleanup_errors',[])+[
                    dict(phase='provider_revoke',type='TimeoutError' if pending else coordinator.cleanup_error,
                         reason=reason)]
            if primary is None and error is not None:raise error
