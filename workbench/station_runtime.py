"""Process-local custody adapter inside the release-verified embedded host.

The opener is linked into that host. No station factory is selected from
Python configuration. This module issues neither signatures nor tickets.
"""
from contextlib import contextmanager
import hashlib
import json
import math
import os
import socket
import threading
import time

from .guest_baseline import ServiceGeneration
from .owned_adb import _Endpoint
from .station_deployment import _INTENT


def require(ok):
    if not ok:
        raise ValueError('station_runtime_binding')


class ManagedStation:
    def __init__(self, provider):
        self.provider=provider
        self.pid=os.getpid()
        self.lock=threading.Lock()
        self.phase='new'
        self.claim=None

    def enrollment(self):
        require(os.getpid()==self.pid)
        return self.provider.enrollment()

    def authorize(self,body,deadline):
        require(os.getpid()==self.pid and type(body) is bytes and len(body)<=16384)
        claim=json.loads(body)
        require(type(claim) is list and len(claim)==18 and claim[:7]==list(_INTENT)
                and type(claim[12]) is int and claim[12]==self.pid
                and math.isfinite(deadline) and time.monotonic()<deadline
                and type(claim[15]) is int and claim[15]==int(deadline*1e9)
                and type(claim[16]) is int and claim[16]>=claim[15])
        with self.lock:
            require(self.phase=='new')
            self.phase='issuing'
            self.claim=(claim[8],claim[13],claim[14])
            self.run_ns=claim[16]
            self.lease_identity=claim[17]
            self.body=body
            self.deadline=deadline
        signature=self.provider.authorize(body,deadline)
        with self.lock:
            require(self.phase=='issuing' and time.monotonic()<deadline
                    and type(signature) is bytes and 0<len(signature)<=1024)
            self.signature=signature
            self.phase='signed'
        return signature

    def activate(self,body,signature,deadline):
        with self.lock:
            require(os.getpid()==self.pid and self.phase=='signed' and body==self.body
                    and signature==self.signature and time.monotonic()<deadline<=self.deadline)
            self.phase='redeeming'
        # The independent custodian atomically redeems; the outer deployment
        # has already verified the signature and current exclusive lease.
        raw=self.provider.activate(body,signature,deadline)
        ticket=IssuedTicket(raw,self.claim[1],self.claim[0],self.run_ns,self.lease_identity)
        with self.lock:
            require(self.phase=='redeeming' and time.monotonic()<deadline)
            self.phase='active'
            return ticket

    def revoke_reservation(self,resource,key,nonce,end):
        with self.lock:
            require(os.getpid()==self.pid and self.claim==(resource,key,nonce)
                    and self.phase in ('issuing','signed','redeeming','active'))
            self.phase='revoking'
        return self.provider.revoke_reservation(resource,key,nonce,end) is True


class OwnedTicket:
    """Only the activated ticket can observe or revoke its own instance."""
    def __init__(self,raw,key):
        self.raw,self.key,self.pid=raw,key,os.getpid()
        self.generation=raw.generation
        require(type(self.generation) is ServiceGeneration)
        self.phase='new'
        self.selected=None
        self.launched=False
        self.handle=None

    def check(self,end):
        require(self.pid==os.getpid() and self.raw.generation is self.generation
                and time.monotonic()<end)

    def require_observers(self):
        # The adapter always has these methods. Require the actual ticket's
        # observation and ownership hooks before spending the launch attempt.
        for name in ('observe_android','observe_peer_exit','peer_instance','owns_peer'):
            require(callable(getattr(self.raw,name,None)))

    def ready(self,end):
        self.check(end)
        self.require_observers()
        result=self.phase=='new' and self.raw.ready(end) is True
        self.require_observers()
        self.check(end)
        return result

    def bind(self,endpoint,sock,tid,end):
        self.check(end)
        require(self.phase=='new' and type(endpoint) is _Endpoint and endpoint.sealed is True
                and type(sock) is socket.socket and sock.family==socket.AF_UNIX
                and type(tid) is int and 0<tid<2**64 and self.generation is not endpoint.generation)
        self.phase='binding'
        require(self.raw.bind(endpoint,sock,tid,end) is True)
        self.selected=(endpoint,sock,tid)
        self.phase='bound'
        return self.current(endpoint,tid,end)

    def current(self,endpoint,tid,end):
        self.check(end)
        return (self.phase=='bound' and endpoint is self.selected[0] and type(tid) is int and tid==self.selected[2]
                and self.selected[1].fileno()>=0 and self.raw.current(endpoint,tid,end) is True)

    def context(self,end):
        require(self.selected is not None)
        endpoint,sock,tid=self.selected
        require(self.current(endpoint,tid,end))
        return endpoint,sock,tid

    def installed(self,end):
        context=self.context(end)
        # Independent authority read: no ambient installed(end) fallback.
        # The coordinator separately measures the fixed bytes on its reader.
        rows=self.raw.installed_on(*context,self.key,end)
        self.context(end)
        return rows

    def launch_peer(self,endpoint,tid,key,end):
        self.require_observers()
        require(not self.launched and key==self.key and self.current(endpoint,tid,end))
        # Both current() and provider attribute lookup can consume budget.
        launch=self.raw.launch_peer
        self.require_observers()
        self.check(end)
        self.launched=True
        self.handle=launch(endpoint,tid,key,end)
        require(self.handle is not None and type(self.handle) not in (bool,int,str,bytes))
        return self.handle

    def peer_instance(self,endpoint,tid,key,end):
        require(key==self.key and self.current(endpoint,tid,end))
        result=self.raw.peer_instance(endpoint,tid,key,end)
        require(self.handle is not None and result[0] is self.handle)
        return result

    def owns_peer(self,handle,g,endpoint,tid,stream,end):
        return (self.handle is not None and handle is self.handle and self.current(endpoint,tid,end)
                and self.raw.owns_peer(handle,g,endpoint,tid,stream,end) is True)

    def observe_android(self,op,end):
        self.context(end)
        require(op in ('started','terminal'))
        return self.raw.observe_android(op,end)

    def observe_peer_exit(self,end):
        self.context(end)
        result=self.raw.observe_peer_exit(end)
        require(self.handle is not None and result[0] is self.handle)
        return result

    def unbind(self,end):
        self.check(end)
        require(self.phase=='bound')
        self.phase='unbinding'
        require(self.raw.unbind(end) is True)
        self.phase='unbound'
        return True

    def release(self,end):
        self.check(end)
        require(self.phase in ('new','unbound'))
        self.phase='releasing'
        result=self.raw.release(end)
        require(type(result) is bool)
        self.phase='closed' if result else 'denied'
        return result

    def revoke(self):
        require(self.pid==os.getpid() and self.phase not in ('closed','revoking'))
        self.phase='revoking'
        return self.raw.revoke() is True


class IssuedTicket(OwnedTicket):
    """Product side of a redeemed intent. No discovery or network connect."""
    def __init__(self,raw,key,resource,run_ns,identity):
        super().__init__(raw,key)
        self.resource,self.run_ns=resource,run_ns
        self.identity=identity
        self.once=threading.Lock()
        self.first=None
        self.peer_generation=self.session=None
        self.exited=False
        self.armed=False

    def ready(self,end):
        require(not self.armed)
        for name in ('installed_on','bind','current','launch_peer','unbind','release','revoke'):
            require(callable(getattr(self.raw,name,None)))
        self.armed=super().ready(end)
        return self.armed

    def check(self,end):
        super().check(end)
        require(int(end*1e9)<=self.run_ns)

    @contextmanager
    def selection(self,endpoint,lease,serial,live,end):
        self.check(end)
        require(self.armed and type(endpoint) is _Endpoint and endpoint.sealed is True
                and endpoint.address[0]=='sealed-unix'
                and endpoint.generation is not self.generation
                and hashlib.sha256(serial.encode()).hexdigest()==self.resource
                and self.phase=='new' and self.once.acquire(blocking=False))
        def validate(limit):
            require(type(self.identity) is list and len(self.identity)==9
                    and all(type(v) is int for v in self.identity[1:])
                    and self.identity==['workbench.held-lease/1',*lease.bind_station()]
                    and lease.acquired
                    and not lease.finished and lease.key==self.resource
                    and lease.verification_key==self.key and self.phase=='new')
            self.check(limit)

        dispatched=None
        @contextmanager
        def permit(sock,limit):
            # wire_guard already holds the lease and foreground ADB generation.
            nonlocal dispatched
            with self.generation.sending(limit):
                validate(limit)
                require(dispatched is None and type(sock) is socket.socket
                        and sock.family==socket.AF_UNIX and sock.fileno()>=0)
                dispatched=sock
                yield

        with endpoint.selection(serial,live,end,permit=permit) as result:
            sock,reply,guard,_=result
            tid=reply.get('transport_id')
            with lease._claim_lock(end,time.monotonic), endpoint.generation.sending(end), self.generation.sending(end):
                guard(end)
                validate(end)
                require(sock is dispatched and reply.get('reply')=='OKAY'
                        and type(tid) is int and 0<tid<2**64)
                self.first=(endpoint,sock,tid)
            try:
                yield result
            finally:
                self.first=None

    def bind(self,endpoint,sock,tid,end):
        require(self.first is not None and self.first[0] is endpoint
                and self.first[1] is sock and self.first[2]==tid)
        return super().bind(endpoint,sock,tid,end)

    def current(self,endpoint,tid,end):
        return self.first is not None and super().current(endpoint,tid,end)

    def installed(self,end):
        # Read once per side of the separate byte measurement. Keep the
        # independently reported values, never fill a missing field from pins.
        from .helper_admission import PACKAGES
        rows=super().installed(end)
        require(type(rows) is dict and set(rows)==set(PACKAGES))
        for row in rows.values():
            require(type(row) is dict and type(row.get('version_code')) is int
                    and type(row.get('signer_sha256')) is str
                    and type(row.get('installed_apk_sha256s')) is list
                    and len(row['installed_apk_sha256s'])==1)
        self.check(end)
        return rows

    def peer_instance(self,endpoint,tid,key,end):
        handle,g,digest=super().peer_instance(endpoint,tid,key,end)
        self.check(end)
        require(type(g) is str and g.strip() and self.peer_generation in (None,g))
        self.peer_generation=g
        return handle,g,digest

    def observe_android(self,op,end):
        require(self.handle is not None and self.peer_generation is not None
                and ((op=='started' and self.session is None and not self.exited)
                     or (op=='terminal' and self.exited)))
        row=super().observe_android(op,end)
        endpoint,_,tid=self.context(end)
        require(type(row) is dict and row.get('instance') is self.handle
                and row.get('endpoint') is endpoint and row.get('lease')==self.key
                and type(row.get('transport')) is int and row['transport']==tid
                and row.get('generation')==self.peer_generation
                and type(row.get('session')) is str and row['session'].strip())
        if op=='started':
            self.session=row['session']
        else:
            require(row['session']==self.session)
        return row

    def observe_peer_exit(self,end):
        require(self.session is not None and not self.exited)
        handle,g,sid=super().observe_peer_exit(end)
        self.context(end)
        require(g==self.peer_generation and sid==self.session)
        self.exited=True
        return handle,g,sid
