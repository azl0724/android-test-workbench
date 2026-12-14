"""In-process recovery collector candidate; not part of Run or deployment.

Consumes only pre-bound, resource-specific owner handles. The existing owners,
not this collector, must supply their actual admission locks and live sets.
No fallback to a new empty registry, a default listener, or a device serial.
"""
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
import hashlib
import os
import select
import socket
import threading
import time

from scripts.review_current_baseline import QUERY, _require, _validate, assess
from workbench import station_deployment as dep
from workbench.deployment_identity import Identity
from workbench.device_lease import DeviceLease, operator_root
from workbench.guest_baseline import ServiceGeneration, _recv, _remaining
from workbench.local_operator import first_grant, inputs, source


@dataclass(frozen=True, slots=True)
class Inventory:
    """Borrowed live owner state. Lock covers pending, active and uncertain
    instances, including changes to the epoch and retirement of this owner.
    """
    instance: str
    kind: str
    resource: str
    epoch: int
    admission: object
    lifetime: ServiceGeneration
    outstanding: set


def _quiet(sock):
    _require(sock.family==socket.AF_UNIX and sock.type==socket.SOCK_STREAM
             and select.select([sock],[],[sock],0)==([],[],[]))


class _Collector:
    def __init__(self, expected, plan, generation, owners, streams):
        self.bound=expected
        self.plan=plan
        self.generation=generation
        self.owners=tuple(owners)
        self.streams=tuple(streams)
        self.used=threading.Lock()
        self.round=0
        self.stage='new'

    def _live(self,end):
        _remaining(end)
        p=self.plan
        b=self.bound
        _require(type(p) is dep._Deployment and type(p.final) is Identity
                 and p.pid==os.getpid() and p.resource==b.resource
                 and p.command=='run' and p.initial_only is True and not p.navigation
                 and first_grant(p.grant) and p.final.digest==b.deployment
                 and p.final.policy==p.policy and not p.reservation.cancelled)
        p.final.current(end)
        _remaining(end)
        p.release.commit(end)
        _remaining(end)
        for entry in self.owners:
            entry.lifetime.check_live()
            _require(not entry.outstanding)
        self.generation.check_live()
        _remaining(end)

    @contextmanager
    def exclude(self,identity,end):
        _require(self.used.acquire(False))
        b=self.bound
        _validate(b,identity[0])
        expected={('sessions',x) for x in b.sessions}|{('forwards',x) for x in b.forwards}
        _require(type(self.generation) is ServiceGeneration and len(self.owners)==len(expected)
                 and len(self.streams)==2 and self.streams[0] is not self.streams[1])
        locks={}
        for entry in self.owners:
            _require(type(entry) is Inventory and (entry.kind,entry.instance) in expected
                     and entry.resource==b.resource and type(entry.epoch) is int and entry.epoch==b.epoch
                     and type(entry.lifetime) is ServiceGeneration and type(entry.outstanding) is set
                     and type(entry.admission) is type(threading.Lock()))
            expected.remove((entry.kind,entry.instance))
            locks[id(entry.admission)]=entry.admission
        _require(not expected)
        self.identity=identity
        with ExitStack() as stack:
            for key in sorted(locks):
                lock=locks[key]
                _require(lock.acquire(timeout=_remaining(end)))
                stack.callback(lock.release)
            self._live(end)
            for sock in self.streams:_quiet(sock)
            self.stage='idle'
            try:
                yield b
                _require(self.stage=='complete')
                self._live(end)
            finally:
                self.stage='closed'

    def current(self,challenge,end):
        _require(self.stage not in ('new','closed') and challenge[0]==self.identity
                 and challenge[1] in (self.round,self.round+1))
        self._live(end)
        return self.bound

    @contextmanager
    def read_idle(self,query,challenge,current,end):
        _require(query==QUERY and self.stage=='idle' and challenge==(self.identity,self.round+1)
                 and self.round<2)
        sock=self.streams[self.round]
        self.round+=1
        self.stage='reading'
        # Only a domain-separated challenge goes to the already authenticated
        # local reader. Never send shell text or select a device here. The
        # reader must independently authorize the fixed QUERY and recheck its
        # own held selection before each real operation. Echo is correlation,
        # not peer authentication. One stream per round, no reconnect.
        request=b'WBIQ'+hashlib.sha256(dep._encode([challenge, self.bound.transport,
                dep._sha(QUERY)])).digest()
        with self.generation.sending(end):
            current()
            _quiet(sock)
            sock.setblocking(False)
            _remaining(end)
            _require(sock.send(request)==len(request))
        _require(_recv(sock,len(request),end)==b'WBIR'+request[4:])
        current()
        yield sock
        self.stage='sessions'

    def _inventory(self,kind,challenge,end):
        _require(self.stage==kind and challenge==(self.identity,self.round))
        self.current(challenge,end)
        rows={}
        for entry in self.owners:
            if entry.kind==kind:
                # No listing or publication of identifiers, even on failure.
                _require(not entry.outstanding)
                rows[entry.instance]=()
        self.stage=('forwards' if kind=='sessions' else
                    'idle' if self.round==1 else 'complete')
        return challenge,kind,rows

    def sessions(self,challenge,end):
        return self._inventory('sessions',challenge,end)

    def forwards(self,challenge,end):
        return self._inventory('forwards',challenge,end)


def collect(original, pair, expected, generation, owners, streams, end):
    """Consume two dedicated local reader streams, including on early failure.

    Host-internal only. Neither original reader consent nor first-run approval
    grants these streams. No untrusted plan, inventory or FD import surface.
    """
    with ExitStack() as stack:
        _require(type(streams) is tuple and len(streams)==2)
        for sock in streams:stack.callback(sock.close)
        end=min(end,time.monotonic()+10)
        _remaining(end)
        reference=source(*original,initial=True)
        _remaining(end)
        profile,intent=inputs(reference,*pair)
        _remaining(end)
        plan=dep.load(profile,end=end)
        _remaining(end)
        lease=DeviceLease(profile['serial'],operator_root())
        _require(plan.intent==intent and plan.resource==lease.key==reference[0]
                 and plan.grant==reference[2] and type(plan.release) is dep._ReleaseGeneration)
        _remaining(end)
        return assess(lease,expected,_Collector(expected,plan,generation,owners,streams),end)
