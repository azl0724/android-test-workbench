"""Process-local custody adapter inside the release-verified embedded host.

The opener is linked into that host. No station factory is selected from
Python configuration. This module issues neither signatures nor tickets.
"""
from contextlib import ExitStack, contextmanager
import hashlib
import json
import math
import os
import re
import secrets
import socket
import threading
import time

from .guest_baseline import ServiceGeneration
from .owned_adb import _Endpoint
from .mac_bootstrap import MacBootstrapTicket, lifetime_receipt
from .station_deployment import (_INTENT, _CancelDeferred, _check_dispatch, _encode,
                                 _enrollment, _local_cancel, _verify)


def require(ok):
    if not ok:
        raise ValueError('station_runtime_binding')


def _activation_frame(body, signature, ack):
    # Only fixed length commitments leave the Mac with the detached proof.
    # No resource, lease descriptor, local deadline or Python handle.
    require(type(body) is bytes and 0<len(body)<=16384
            and type(signature) is bytes and 0<len(signature)<=1024
            and type(ack) is bytes and 0<len(ack)<=1024)
    return (b'WBR1'+hashlib.sha256(body).digest()+hashlib.sha256(signature).digest()
            +len(ack).to_bytes(2,'big')+ack)


def _inventory_batch(record,phase,previous,challenge):
    """WBO1 only on the authenticated record path. No grants on this wire."""
    from .helper_admission import PACKAGES
    require(type(record) is bytes and len(record)==69+72*len(PACKAGES)
            and record[:5]==b'WBO1'+bytes([phase+1])
            and record[5:37]==previous and record[37:69].hex()==challenge)
    samples={}
    for n,name in enumerate(PACKAGES):
        offset=69+72*n
        version=int.from_bytes(record[offset:offset+8],'big')
        require(version<2**63)
        samples[name]=dict(version_code=version,
                           signer_sha256=record[offset+8:offset+40].hex(),
                           installed_apk_sha256s=[record[offset+40:offset+72].hex()])
    return dict(challenge=challenge,components=samples)


class ManagedStation:
    def __init__(self, provider, sealed=False):
        self.sealed=sealed
        self.provider=provider
        self.pid=os.getpid()
        self.lock=threading.Lock()
        self.issue_commit=threading.RLock()
        self.phase='new'
        self.claim=None
        self.ticket=None

    def enrollment(self):
        require(os.getpid()==self.pid)
        return self.provider.enrollment()

    def authorize(self,body,deadline):
        require(os.getpid()==self.pid and type(body) is bytes and len(body)<=16384)
        claim=json.loads(body)
        require(type(claim) is list and len(claim)==18 and body==_encode(claim)
                and _encode(claim[:7])==_encode(list(_INTENT))
                and claim[10] in ('run','retest')
                and all(type(claim[i]) is str and re.fullmatch('[0-9a-f]{64}',claim[i])
                        for i in (7,8,11,13,14))
                and type(claim[12]) is int and claim[12]==self.pid
                and math.isfinite(deadline) and time.monotonic()<deadline
                and type(claim[15]) is int and claim[15]==int(deadline*1e9)
                and type(claim[16]) is int and claim[16]>=claim[15]
                and type(claim[17]) is list and len(claim[17])==9
                and claim[17][:2]==['workbench.held-lease/1',os.getuid()]
                and all(type(n) is int for n in claim[17][1:]))
        with self.lock:
            require(self.phase=='new' and time.monotonic()<deadline)
            self.claim=(claim[8],claim[13],claim[14])
            self.phase='checking'
        # Re-measure the mapped launcher and the independent enrollment at
        # issuance, not just at profile preparation. Never sign a stale scope.
        with _check_dispatch('issue',body,deadline,claim) as lease:
            pass
        enrolled=_enrollment(deadline)[:7]
        resource,grant,public,_,pin,_,_=enrolled
        require(claim[7:10]==[pin,resource,grant]
                and self.enrollment()==(resource,grant,public))
        issue=self.provider.authorize
        # Acquire state before lease, but retain only the lease and issue
        # barrier across the provider call. A failed final check leaves the
        # native slot untouched: revocation still belongs to checking.
        with self.issue_commit, ExitStack() as commit:
            with self.lock:
                require(self.phase=='checking' and time.monotonic()<deadline)
                commit.enter_context(lease._claim_lock(deadline,time.monotonic))
                with _check_dispatch('issue',body,deadline,claim,enrolled):
                    self.run_ns=claim[16]
                    self.lease_identity=claim[17]
                    self.body=body
                    self.deadline=deadline
                    self.phase='issuing'
            signature=issue(body,deadline)
        def remaining():
            left=deadline-time.monotonic()
            require(left>0 and os.getpid()==self.pid)
            return left
        remaining()
        _verify(public,body,signature,remaining)
        require(self.enrollment()==(resource,grant,public))
        with self.lock:
            require(self.phase=='issuing' and time.monotonic()<deadline
                    and type(signature) is bytes and 0<len(signature)<=1024)
            self.signature=signature
            self.enrolled=enrolled
            self.phase='signed'
        return signature

    def activate(self,body,signature,deadline):
        with self.lock:
            require(os.getpid()==self.pid and self.phase=='signed'
                    and type(body) is bytes and body==self.body
                    and type(signature) is bytes and signature==self.signature
                    and time.monotonic()<deadline<=self.deadline)
            self.phase='redeeming'
        # The independent custodian atomically redeems; the outer deployment
        # has already verified the signature and current exclusive lease.
        activate=self.provider.activate
        require(self.enrollment()==self.enrolled[:3])
        require(_enrollment(deadline)[:7]==self.enrolled)
        with self.lock:
            require(self.phase=='redeeming' and time.monotonic()<deadline)
            with _check_dispatch('redeem',body,deadline,json.loads(body),self.enrolled):
                self.phase='dispatched'
        result=activate(body,signature,deadline)
        if self.sealed:
            require(type(result) is tuple and len(result)==3)
            raw,ack,original=result
            require(type(original) is ServiceGeneration)
            frame=_activation_frame(body,signature,ack)
        else:
            raw,frame,original=result,None,None
        ticket=IssuedTicket(raw,self.claim[1],self.claim[0],self.run_ns,self.lease_identity,
                            activation=frame,original=original)
        with self.lock:
            if self.phase=='dispatched' and time.monotonic()<deadline:
                ticket.check_delivery(deadline)
                self.ticket=ticket
                self.phase='active'
                return ticket
        # A late raw result cannot escape, even if reservation revoke raced
        # the provider. Never call external code under the commit lock.
        ticket.generation.revoke_until(deadline)
        raise ValueError('station_runtime_binding')

    def revoke_reservation(self,resource,key,nonce,end):
        receipt=_local_cancel(resource,key,nonce,end)
        # Use the issuance lock order. Only an untouched reservation may be
        # handed back to the coordinator for a later cleanup attempt.
        with ExitStack() as held:
            for lock in (self.issue_commit,self.lock):
                left=end-time.monotonic()
                if not (0<left<=threading.TIMEOUT_MAX and lock.acquire(timeout=left)):
                    raise _CancelDeferred()
                held.callback(lock.release)
            if time.monotonic()>=end:raise _CancelDeferred()
            require(os.getpid()==self.pid)
            if self.phase=='new':
                require(all(type(x) is str and re.fullmatch('[0-9a-f]{64}',x)
                            for x in (resource,key,nonce)))
                self.claim=(resource,key,nonce)
                self.phase='revoked'
                return True
            require(self.claim==(resource,key,nonce))
            if self.phase=='checking':
                self.phase='revoked'
                return True
            require(self.phase in ('issuing','signed','redeeming','dispatched','active','draining'))
            self.phase='draining'
            ticket=self.ticket
        # Draining is local and repeatable for this claim only. Never wait
        # under the station lock for a sender leaving the generation.
        if ticket is not None and not ticket.generation.revoke_until(end):
            raise _CancelDeferred()
        revoke=self.provider.revoke_reservation
        left=end-time.monotonic()
        if not (0<left<=threading.TIMEOUT_MAX and self.lock.acquire(timeout=left)):
            raise _CancelDeferred()
        try:
            require(self.phase=='draining' and self.ticket is ticket)
            if time.monotonic()>=end:raise _CancelDeferred()
            self.phase='revoking'  # From here a lost reply is never retried.
            if receipt is not None:receipt.settled.set()
        finally:
            self.lock.release()
        confirmed=False
        try:
            confirmed=revoke(resource,key,nonce,end) is True
        except _CancelDeferred as exc:
            raise ValueError('station_runtime_binding') from exc
        finally:
            left=end-time.monotonic()
            if 0<left<=threading.TIMEOUT_MAX and self.lock.acquire(timeout=left):
                try:
                    self.phase='revoked' if confirmed and time.monotonic()<end else 'unconfirmed'
                finally:
                    self.lock.release()
        return confirmed and time.monotonic()<end


class OwnedTicket:
    """Only the activated ticket can observe or revoke its own instance."""
    def __init__(self,raw,key,*,original=None):
        self.raw,self.key,self.pid=raw,key,os.getpid()
        self._generation=raw.generation if original is None else original
        require(type(self.generation) is ServiceGeneration and raw.generation is self.generation)
        if original is not None:
            original.check_live()
        self.phase='new'
        self.selected=None
        self.cleanup_failure=None
        self._cleanup_once={'unbind':threading.Lock(),'release':threading.Lock()}
        self.launched=False
        self.handle=None

    @property
    def generation(self):
        return self._generation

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

    def _settle(self,op,end):
        release=op=='release'
        pending='releasing' if release else 'unbinding'
        allowed=('new','unbound') if release else ('bound',)
        generation=self.generation
        # Even a missing hook or stale generation leaves a reportable,
        # single-use cleanup attempt. Never wait on provider I/O under lock.
        require(self.phase in allowed and self._cleanup_once[op].acquire(blocking=False))
        try:
            call=getattr(self.raw,op)
            with generation.sending(end):
                self.check(end)
                require(self.phase in allowed)
                generation.check_live()
                self.phase=pending
            result=call(end)
            with generation.sending(end):
                self.check(end)
                require(self.phase==pending and type(result) is bool and (release or result))
                generation.check_live()
                from .station_exchange import _BoundReservation
                closed='closing_owner' if type(self.raw) is _BoundReservation else 'closed'
                self.phase=(closed if result else 'denied') if release else 'unbound'
                return result
        except BaseException as exc:
            self.cleanup_failure=dict(phase='provider_'+op,type=type(exc).__name__,
                                      reason='driver_provider_'+op+'_unconfirmed')
            if self.phase==pending or self.phase in allowed:
                self.phase='unconfirmed'
            raise

    def unbind(self,end):
        return self._settle('unbind',end)

    def release(self,end):
        return self._settle('release',end)

    def revoke(self):
        require(self.pid==os.getpid() and self.phase not in ('closed','revoking'))
        self.phase='revoking'
        require(self.raw.generation is self.generation)
        return self.raw.revoke() is True


class IssuedTicket(OwnedTicket):
    """Product side of a redeemed intent. No discovery or network connect."""
    def __init__(self,raw,key,resource,run_ns,identity,*,activation=None,original=None):
        require(activation is None or type(original) is ServiceGeneration)
        super().__init__(raw,key,original=original)
        self.resource,self.run_ns=resource,run_ns
        self.identity=identity
        self.once=threading.Lock()
        self.first=None
        self._lease=None
        self.peer_generation=self.session=None
        self.exited=False
        self.armed=False
        self.reads=0
        self._reading=False
        self._activation=activation
        self._needs_activation=activation is not None
        self.bootstrap=MacBootstrapTicket(self.generation,resource,key,run_ns)
        self.delete_receipt=None
        self.private_lifetime=None
        self.runner_result=None
        self.observer_pending=False
        self.observer_close=threading.Lock()
        self.observer_receipt=None
        self._retire_observer=None
        self._inventory_link=None
        self.inventory=None
        self.watch=None
        self.started=None
        self.terminal=False
        self.observed=set()

    def check_delivery(self,end):
        require(self.pid==os.getpid() and int(end*1e9)<=self.run_ns)
        require(self.raw.generation is self.generation)
        require(time.monotonic()<end)
        self.generation.check_live()

    def require_observers(self):
        # Recheck the underlying custody port, not just the wrapper. This
        # also runs after raw.current and launch lookup in launch_peer.
        super().require_observers()
        if self._needs_activation:
            for hook in ('activation_stream','close_observer'):
                require(callable(getattr(self.raw,hook,None)))
        for name in ('installed_on','bind','current','launch_peer','unbind','release','revoke'):
            require(callable(getattr(self.raw,name,None)))

    def ready(self,end):
        require(not self.armed)
        self.armed=super().ready(end)
        return self.armed

    def check(self,end):
        super().check(end)
        require(int(end*1e9)<=self.run_ns)

    def revoke(self):
        # Direct ticket revocation uses the coordinator's same commit barrier.
        # The provider's acknowledgement is awaited outside the barrier.
        require(self.pid==os.getpid() and self.phase not in ('closed','revoking'))
        self.generation.revoke()
        return super().revoke()

    @contextmanager
    def selection(self,endpoint,lease,serial,live,end,*,startup_end=None):
        cleanup_end=end
        if startup_end is not None:
            end=min(end,startup_end)
        self.require_observers()
        self.check(end)
        require(self.armed and type(endpoint) is _Endpoint and endpoint.sealed is True
                and endpoint.address[0]=='sealed-unix'
                and endpoint.generation is not self.generation
                and hashlib.sha256(serial.encode()).hexdigest()==self.resource
                and self.phase=='new' and self.once.acquire(blocking=False))
        def validate(limit):
            self.require_observers()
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
                yield self.generation.check_live

        if self._needs_activation and endpoint.initial is not None:
            # The original lease/console, sealed daemon and redeemed ticket
            # are necessary even for initial transfer. Only the explicitly
            # enrolled operator profile can have a matching child allowance.
            endpoint.initial(serial,live,end,permit)
            require(dispatched is not None)
            # One separate write permit for tport. The endpoint has spent
            # its connect slot, and selection() itself is one-shot.
            dispatched=None
        with endpoint.selection(serial,live,end,permit=permit) as result:
            sock,reply,guard,_=result
            tid=reply.get('transport_id')
            with lease._claim_lock(end,time.monotonic), endpoint.generation.sending(end), self.generation.sending(end):
                guard(end)
                validate(end)
                require(sock is dispatched and reply.get('reply')=='OKAY'
                        and type(tid) is int and 0<tid<2**64)
                self.bootstrap.bind(lease,endpoint,sock,tid,end)
                self.first=(endpoint,sock,tid)
                self._lease=lease
                from .station_exchange import _BoundReservation
                if type(self.raw) is _BoundReservation:
                    from .carrier import InventoryPort
                    require(not hasattr(self.raw,'port'))
                    self.raw.port=InventoryPort(self.raw,self,serial)
            try:
                yield result
            finally:
                try:
                    if (type(self.raw) is _BoundReservation and self.observer_pending
                            and not self.observer_close.locked()):
                        import sys
                        primary=sys.exc_info()[1]
                        try:self.close_pending(cleanup_end)
                        except BaseException:
                            if primary is None:raise
                finally:
                    self.bootstrap.stop()
                    self.first=None
                    self._lease=None

    @contextmanager
    def _evidence(self,end):
        # Match Coordinator.permission: the requesting thread can already
        # hold verification_claim while waiting for inventory. Never retake
        # its lease lock here. No provider calls or decoding under either lock.
        self.check(end)
        lease,first=self._lease,self.first
        require(lease is not None and first is not None)
        endpoint,sock,tid=first
        with endpoint.generation.sending(end), self.generation.sending(end):
            require(lease.acquired and not lease.finished and lease.verification_key==self.key
                    and self.phase=='bound' and self.first is first
                    and self.selected[0] is endpoint and self.selected[1] is sock
                    and self.selected[2]==tid and time.monotonic()<end)
            self.bootstrap.check(endpoint,sock,tid,end)
            yield

    def bind(self,endpoint,sock,tid,end):
        require(self.first is not None and self.first[0] is endpoint
                and self.first[1] is sock and self.first[2]==tid)
        self.bootstrap.check(endpoint,sock,tid,end)
        return super().bind(endpoint,sock,tid,end)

    def current(self,endpoint,tid,end):
        try:
            if self.first is None or not super().current(endpoint,tid,end):
                self.bootstrap.stop()
                return False
            self.check(end)
            self.bootstrap.check(endpoint,self.first[1],tid,end)
        except BaseException:
            self.bootstrap.stop()
            raise
        return True

    def _first_read(self,read,context,challenge,end):
        # No proof bytes are passed to a provider still waiting to receive.
        # The synchronous receiver pulls once. Never hold either generation
        # across its preparation, Android work or reply wait.
        owner=threading.current_thread()
        first=self.first
        active=True
        delivered=False
        link=None

        def take(*, inventory_record=False):
            nonlocal delivered,link
            require(active and not delivered and threading.current_thread() is owner
                    and type(inventory_record) is bool)
            with self._evidence(end):
                require(self.first is first and self._reading and not self.reads
                        and not self.launched and self._activation is not None
                        and first[0] is context[0] and first[1] is context[1]
                        and first[2]==context[2] and self.raw.generation is self.generation)
                first[0].generation.check_live()
                self.generation.check_live()
                frame=self._activation
                if inventory_record:
                    # The challenge is the one chosen by installed(), never
                    # a value supplied by the receiver. WBR1 stays unchanged.
                    frame=b'WBI1'+bytes.fromhex(challenge)+len(frame).to_bytes(2,'big')+frame
                    link=hashlib.sha256(frame).digest()
                require(time.monotonic()<end)
                self._arm_observer_cleanup()
                self.observer_pending=True
                self._activation=None
                delivered=True
                return frame

        try:
            reply=read(*context,self.key,take,challenge,end)
            require(delivered)
            return reply,link
        finally:
            active=False
            self._activation=None

    def installed(self,end):
        try:
            return self._inventory(end)
        except BaseException:
            # Before selection unwinds, while the exact lease and original
            # stream are still available. Preserve the inventory first error.
            self.bootstrap.stop()
            if self.observer_pending:
                try:self.close_pending(self.run_ns/1e9)
                except BaseException:pass  # recorded separately by close_pending
            raise

    def _inventory(self,end):
        # The authenticated peer invokes FixedHelperInventory.readBound.
        # No grant is copied from the profile, no signer from the build pins.
        from .helper_admission import PACKAGES
        context=self.context(end)
        with self._evidence(end):
            require(not self.launched and not self._reading and self.reads in (0,1))
            phase=self.reads
            self._reading=True  # An incomplete batch is spent, not evidence.
        challenge=secrets.token_hex(32)
        read=self.raw.installed_on
        self.context(end)
        with self._evidence(end):
            activate=phase==0 and self._needs_activation
            require((self._activation is not None)==activate)
        if activate:
            reply,link=self._first_read(read,context,challenge,end)
        else:
            link=self._inventory_link
            reply=read(*context,self.key,challenge,end)
        self.context(end)
        require(type(reply) is tuple and len(reply)==2)
        batch,grants=reply
        next_link=None
        if link is not None:
            # A WBI1 pull commits both reads to record mode. No fallback to
            # a Python mapping, no reuse of a reply from another activation.
            wire=batch
            batch=_inventory_batch(wire,phase,link,challenge)
            next_link=hashlib.sha256(wire).digest()
        require(type(batch) is dict and set(batch)=={'components','challenge'}
                and batch['challenge']==challenge and type(grants) is dict
                and set(grants)==set(PACKAGES))
        samples=batch['components']
        require(type(samples) is dict and set(samples)==set(PACKAGES))
        rows={}
        for package in PACKAGES:
            sample=samples[package]
            require(type(sample) is dict and set(sample)=={
                'version_code','signer_sha256','installed_apk_sha256s'})
            version=sample['version_code']
            signer=sample['signer_sha256']
            files=sample['installed_apk_sha256s']
            grant=grants[package]
            require(type(version) is int and 0<=version<2**63
                    and type(files) is list and len(files)==1
                    and all(type(d) is str and re.fullmatch('[0-9a-f]{64}',d)
                            for d in (signer,files[0]))
                    and type(grant) is str and grant.strip())
            rows[package]=dict(version_code=version,signer_sha256=signer,
                               installed_apk_sha256s=[files[0]],authorization_ref=grant)
        frozen=json.dumps(rows,sort_keys=True)
        if phase:
            require(frozen==self.inventory)
        with self._evidence(end):
            context[0].generation.check_live()
            self.generation.check_live()
            from .station_exchange import _BoundReservation
            if type(self.raw) is _BoundReservation:self.raw.check_carrier(end)
            if phase==0:
                self.inventory=frozen
                self._inventory_link=next_link
            else:
                self.watch=challenge
                self._inventory_link=None
            self.reads=phase+1
            self._reading=False
        return rows

    def _arm_observer_cleanup(self):
        # Captured exactly when the single-use activation leaves custody.
        # This permits only closing that attempt, never another activation,
        # unbind/release confirmation, UI or access to the daemon.
        from .mac_bootstrap import _identity
        require(self._retire_observer is None and not self.observer_pending)
        first,lease,raw,key=self.first,self._lease,self.raw,self.key
        endpoint,sock,tid=first
        socket_id=_identity(sock)
        close=raw.close_observer
        require(callable(close))
        daemon,authority,run_ns=endpoint.generation,self.generation,self.run_ns
        def retire(end):
            def validate():
                self.check(end)
                require(self._lease is lease and lease.acquired and not lease.finished
                        and lease.verification_key==key==self.key and lease.key==self.resource
                        and self.first is first and self.raw is raw and raw.generation is authority
                        and endpoint.generation is daemon and _identity(sock)==socket_id
                        and self.run_ns==run_ns and self.observer_pending)
                lease.check_station()
                require(time.monotonic()<end)
            validate()
            require(close(endpoint,sock,tid,key,end) is True)
            validate()
        self._retire_observer=retire

    def close_pending(self,end):
        if not self.observer_pending:return
        end=min(end,self.run_ns/1e9,time.monotonic()+1)
        require(time.monotonic()<end and self.observer_close.acquire(False))
        self.observer_receipt='unknown'
        try:
            require(self._retire_observer is not None)
            self._retire_observer(end)
            self.observer_receipt='confirmed'
            self.observer_pending=False
        except BaseException as exc:
            self.cleanup_failure=dict(phase='observer_close',type=type(exc).__name__,
                                      reason='driver_observer_close_unconfirmed')
            raise

    def unbind(self,end):
        self.close_pending(end)
        return super().unbind(end)

    def release(self,end):
        from .station_exchange import _BoundReservation
        if type(self.raw) is not _BoundReservation:return super().release(end)
        # The authenticated cancel intentionally revokes this generation.
        # Finish the generation-protected detach first; never re-open it
        # to acknowledge the separate durable Owner receipt.
        if not super().release(end):return False
        try:
            require(self.phase=='closing_owner')
            raw=self.raw
            plan=raw.plan
            require(plan.revoke_reservation(self.resource,self.key,end) is True)
            receipt=plan.reservation.cancellation
            require(raw is self.raw and raw.origin is self.generation is raw.generation
                    and receipt.local and receipt.done.is_set() and receipt.confirmed
                    and receipt.settled.is_set() and time.monotonic()<end)
            self.phase='closed'
            return True
        except BaseException as exc:
            self.phase='unconfirmed'
            self.cleanup_failure=dict(phase='provider_release',type=type(exc).__name__,
                                      reason='driver_provider_release_unconfirmed')
            raise

    def prepare_observer(self,end):
        require(self.reads==2 and self.watch is not None and not self.launched)
        if self._needs_activation:
            self._retain_stream('observer',end)

    def _retain_stream(self,role,end):
        # Only the original custody object may hand over its authenticated
        # stream; no descriptor or challenge is supplied by the CLI.
        endpoint,sock,tid=self.context(end)
        get=self.raw.activation_stream
        stream=get(role,endpoint,sock,tid,self.key,self.watch,end)
        with self._evidence(end):
            self.bootstrap.retain(role,stream,end)
        if role=='runner':
            self.bootstrap.start_drain()

    def confirm_peer_delete(self,handle,g,sid,end):
        require(self.started is not None and not self.exited and self.delete_receipt is None
                and handle is self.handle and g==self.peer_generation and sid==self.session
                and self.watch is not None)
        if not self._needs_activation:
            # Non-redeemed laboratory station uses its own instance
            # transport. Never fall back from a sealed WBR1 attempt.
            with self._evidence(end):
                require(self.delete_receipt is None)
                self.delete_receipt='unknown'
            require(self.raw.confirm_peer_delete(handle,g,sid,end) is True)
            with self._evidence(end):
                self.delete_receipt='confirmed'
            return True
        from .carrier import RunnerInstance
        if type(handle) is RunnerInstance:
            require(self.raw.port.peer is handle and self.raw.port.ticket is self)
            self.delete_receipt='unknown'
            self.raw.port.drain.received_delete(handle,g,sid,end)
            self.delete_receipt='confirmed'
            return True
        lease=self._lease
        with lease._claim_lock(end,time.monotonic):
            lease.check_station()
            with self._evidence(end):
                require(self.delete_receipt is None)
                self.delete_receipt='unknown'
                digest=self.bootstrap.confirm_delete(self.watch,g,sid,end)
        # Never wait for a response under either generation lock. A local
        # write is not a receipt, and a receipt is not terminal evidence.
        self.bootstrap.acknowledged(digest,end)
        with self._evidence(end):
            self.delete_receipt='confirmed'
        return True

    def launch_peer(self,endpoint,tid,key,end):
        require(self.reads==2 and self.watch is not None)
        if self._needs_activation:
            require(len(self.bootstrap.streams)==2)
        return super().launch_peer(endpoint,tid,key,end)

    def peer_instance(self,endpoint,tid,key,end):
        handle,g,digest=super().peer_instance(endpoint,tid,key,end)
        require(type(g) is str and g.strip())
        if self._needs_activation and self.peer_generation is None:
            self._retain_stream('runner',end)
            from .carrier import RunnerInstance
            if type(handle) is RunnerInstance:
                require(handle.ready.wait(max(0,end-time.monotonic())))
                self.bootstrap.check(*self.first,end)
        with self._evidence(end):
            require(self.peer_generation in (None,g))
            self.peer_generation=g
        return handle,g,digest

    def observe_android(self,op,end):
        require(type(op) is str)
        with self._evidence(end):
            require(op not in self.observed and self.handle is not None and self.peer_generation is not None
                    and ((op=='started' and self.session is None and not self.exited)
                         or (op=='terminal' and self.exited)))
            self.observed.add(op)
        row=super().observe_android(op,end)
        endpoint,_,tid=self.context(end)
        require(type(row) is dict and row.get('instance') is self.handle
                and row.get('endpoint') is endpoint and row.get('lease')==self.key
                and type(row.get('transport')) is int and row['transport']==tid
                and row.get('generation')==self.peer_generation
                and type(row.get('session')) is str and row['session'].strip())
        from .helper_terminal import START_LENGTH, _valid_start, _owned_stops
        life=row.get('lifetime')
        keys=['opened','started']+(['deleted','dead'] if op=='terminal' else [])
        require(not self.terminal and type(life) is dict and set(life)=={'challenge',*keys}
                and type(life['challenge']) is str and life['challenge']==self.watch)
        times=tuple(life[k] for k in keys)
        require(all(type(v) is int and 0<v<2**63 for v in times)
                and all(a<b for a,b in zip(times,times[1:])))
        events=row.get('events')
        require(type(events) is list and len(events)==START_LENGTH+(0 if op=='started' else 6)
                and all(type(e) is list and all(type(x) is str for x in e) for e in events))
        events=[e.copy() for e in events]
        prefix=events[:START_LENGTH]
        require(_valid_start(dict(generation=self.peer_generation,events=prefix),self.key))
        if op=='started':
            session=row['session']
            started=(times,tuple(map(tuple,prefix)))
            with self._evidence(end):
                self.session=session
                self.started=started
        else:
            require(row['session']==self.session and self.started==(times[:2],tuple(map(tuple,prefix)))
                    and events[START_LENGTH:START_LENGTH+2]==[
                        ['peer_delete',self.peer_generation],['exit',self.peer_generation]]
                    and _owned_stops(events[START_LENGTH+2:],self.peer_generation))
            evidence=(self.watch,*times)
            if self._needs_activation:
                require(self.delete_receipt=='confirmed' and self.runner_result is not None)
                evidence=lifetime_receipt(row.get('correlation'),self.watch,self.session,times)
            with self._evidence(end):
                self.private_lifetime=evidence
                self.terminal=True
        # Keep the private lifetime challenge and monotonic samples local.
        return dict(instance=self.handle,endpoint=endpoint,lease=self.key,transport=tid,
                    generation=self.peer_generation,session=self.session,events=events)

    def observe_peer_exit(self,end):
        require(self.session is not None and not self.exited)
        result=None
        if self._needs_activation:
            require(self.delete_receipt=='confirmed')
            result=self.bootstrap.finish_runner(end)
        handle,g,sid=super().observe_peer_exit(end)
        self.context(end)
        require(g==self.peer_generation and sid==self.session)
        with self._evidence(end):
            self.runner_result=result
            self.exited=True
        return handle,g,sid
