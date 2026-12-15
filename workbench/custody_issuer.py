"""Dedicated owner only. No client key, runtime configuration or signing CLI."""
import base64
import json
import os
import threading
import time

from . import station_deployment as dep, station_receipt
from .custody_receiver import _CLIENTS, _claim, _check, _hex


# Private approved build only. Release verifier and independent
# operator selection: (release PEM, application tag,
# command, normalized intent digest, maximum run nanoseconds).
_OWNER = {}


def _point(public):
    # Only an exact DER named-curve P-256 SPKI maps to this hardware path.
    prefix = bytes.fromhex('3059301306072a8648ce3d020106082a8648ce3d030107034200')
    lines = public.splitlines()
    _check(len(lines)>=3 and lines[0]==b'-----BEGIN PUBLIC KEY-----'
           and lines[-1]==b'-----END PUBLIC KEY-----')
    der = base64.b64decode(b''.join(lines[1:-1]),validate=True)
    _check(der.startswith(prefix+b'\x04') and len(der)==len(prefix)+65)
    return der[len(prefix):]


class OwnerIssuer:
    """Receiver holds the durable reservation and the cancellation fence.
    This private handle exists only inside the isolated owner interpreter.
    """
    roots = None

    def __init__(self,policy,hardware,end):
        if policy not in _OWNER or policy not in _CLIENTS or policy not in dep._RELEASE_POLICY:
            raise ValueError('custody_owner_not_approved')
        self.policy = policy
        self.service_end = end
        self.client = _CLIENTS[policy]
        self.entry = _OWNER[policy]
        uid,resource,grant,public = self.client
        release,tag,command,digest,limit = self.entry
        _check(type(tag) is bytes and 1<=len(tag)<=128 and command in ('run','retest')
               and _hex(digest) and type(limit) is int and 0<limit<2**63)
        from .custody_service import _LISTENERS
        from .custody_receiver import _JOURNALS
        from .deployment_identity import verified
        self.final = verified(policy,release,public,resource,grant,uid,_LISTENERS[policy],
                              command,digest,end,owner=(tag,limit,_JOURNALS[policy]))
        image = self.final.images[0][1]
        fields = [dep._sha(public),resource,grant]
        scope = dep._sha(dep._encode([*dep._DOMAIN,*fields]))
        self.pin = dep._sha(dep._encode([*dep._DOMAIN,image,*fields]))
        _check(policy==(dep._sha(release),scope) and
               dep._key_identity(public,end)!=dep._key_identity(release,end))
        self.point = _point(public)
        from .software_boot import enrolled
        self.roots=enrolled(policy,grant,public,release,end)
        _check((type(hardware) is tuple)==bool(self.roots))
        if self.roots:
            _check(command=='run' and limit==60_000_000_000)
            hardware,self.create=hardware
            self.journal=_JOURNALS[policy]
        from .owner_activation import Boot
        from .local_operator import Current, selected
        if getattr(hardware,'__name__',None)=='lookup_directory_first':
            from .local_operator import first_grant
            from .software_boot import digest as key_digest
            _check(first_grant(grant) and self.roots and
                   tag==key_digest(b'workbench.directory-issuer/1'+self.point))
            directory_lookup=hardware
            roles={(tag,self.point):'issuer'}
            for role,point in zip(('current','approval'),self.roots,strict=True):
                roles[key_digest(b'workbench.operator-once/1'+point),point]=role
            def lookup_first(label,point):
                return directory_lookup(label,point,roles[label,point])
            hardware=lookup_first
        if selected(grant):
            from .software_boot import pem
            _check(self.roots and self.roots[0] != self.roots[1])
            self.operator=Current(self,hardware,end)
            self.service_end=end=self.operator.end
            self.activation=Boot(self.final,pem(self.roots[0]),end,software=True)
            self.operator.activate(self.activation)
        else:
            self.activation=Boot(self.final,release,end,software=bool(self.roots))
            self.activation.await_approval(_JOURNALS[policy])
        self.activation.check(end)
        self.hardware = hardware(tag,self.point)
        dep._budget(end)
        self.lock = threading.Lock()
        self.stage = 'fresh'
        self.body = self.proof = None

    def _window(self,run_ns,limit):
        # Only the owner's own clock, fixed process end and enrolled ceiling
        # decide fit. Cancellation remains possible during the drain.
        _check(run_ns < int(self.service_end*1e9)
               and dep.CLEANUP_SECONDS*10**9 < run_ns-time.monotonic_ns() <= limit)

    def _check(self,body,end,cancel=False):
        dep._budget(end)
        _check(self.policy in dep._RELEASE_POLICY and _CLIENTS.get(self.policy)==self.client
               and _OWNER.get(self.policy)==self.entry)
        uid,resource,grant,_ = self.client
        row = _claim(body,json.loads(body)[12],uid,self.pin,resource,grant)
        _,_,command,digest,limit = self.entry
        _check(row[10]==command and row[11]==digest)
        if not cancel:
            _check(int(end*1e9)<=row[15])
            self._window(row[16],limit)
            self.final.current(end)
            self.activation.check(end)
            if self.roots:
                # The Receiver's observation predates the approval wait and
                # any key callbacks. Do not carry it across those boundaries.
                from .custody_receiver import _live
                _live(row,body,end)
        return row

    def carrier(self,body,proof,row,transcript,end):
        from .custody_receiver import _live
        def current():
            _check(self.stage=='redeemed' and self.body==body and self.reserved==proof)
            self.activation.check(end)
            _live(row,body,end)
            self.final.current(end)
            dep._budget(end)
        with self.lock:
            current()
            _check(not hasattr(self,'bound_channel') and len(transcript)==32)
            self.bound_channel=transcript
            expiry=min(row[16],int((self.service_end-dep.CLEANUP_SECONDS)*1e9))
            remaining=expiry-time.monotonic_ns()
            _check(0<remaining<=dep.OWNER_SECONDS*10**9)
            if self.roots:
                self.local.check(end)
                expiry=min(expiry,int((self.local.start+60)*1e9))
                remaining=expiry-time.monotonic_ns()
                _check(remaining>0)
            message=((b'WBLA2' if self.roots else b'WBLA1')+transcript+bytes.fromhex(dep._sha(body)+dep._sha(proof))
                     +remaining.to_bytes(8,'big'))
            if self.roots:
                message+=self.certificate
        signature=self.hardware(message,end)
        with self.lock:
            current()
            _check(time.monotonic_ns()<expiry and 0<len(signature)<=1024)
            if self.roots:
                self.local.check(end)
                _check(8<=len(signature)<=72)
                return message+bytes([len(signature)])+signature+self.local.wire
            return message+signature

    def _issue(self,op,body,proof,end):
        self._check(body,end,cancel=op=='cancel')
        pending=op
        message = body if op=='reserve' else station_receipt._message(op,body,proof)
        with self.lock:
            _check(self.body is None or self.body==body)
            if op=='cancel':
                _check(self.stage not in ('cancel','cancelled'))
            elif op=='reserve':
                _check(self.stage=='fresh')
            else:
                _check(op=='redeem' and self.stage=='reserved' and self.proof==proof)
            self.body,self.proof,self.stage = body,None,op
            dep._budget(end)
            if op!='cancel':
                self._check(body,end)
        if self.roots and op=='redeem':
            self.certificate=self.local.redeem(self,end)
            with self.lock:
                _check(self.stage==op)
                self.local.check(end)
                row=self._check(body,end)
                self.local.check(end)
                # Same lock order as software credential consumption. A close
                # that has already won must veto this independent dispatch.
                from .custody_receiver import _live
                boot=self.activation
                limit=min(end,boot.end)
                _check(boot.lock.acquire(timeout=dep._budget(limit)))
                try:
                    _check(boot.state=='active' and boot.pid==os.getpid()
                           and boot.software is self.local)
                    boot._current()
                    _live(row,body,limit)
                    _check(self.stage==op and self.body==body and self.activation is boot
                           and boot.state=='active' and boot.software is self.local)
                    dep._budget(limit)
                    # This is the one-way commit, not an acknowledgement.
                    # A lost result stays committed or cancelled, never reserved.
                    pending='redeem_committed'
                    self.stage=pending
                finally:
                    boot.lock.release()
        # Neither the issuer lock nor the Boot arbiter spans the callback.
        result = self.hardware(message,end)
        if self.roots and op=='reserve':
            from .software_boot import Reservation
            with self.lock:
                _check(self.stage==op)
                self._check(body,end)
            self.local=Reservation(self,self.create,self.journal,body,result,end)
        if self.roots and op=='redeem':
            self.local.check(end)
        with self.lock:
            _check(self.stage==pending)
            dep._budget(end)
            if op!='cancel':
                self._check(body,end)
            if pending=='redeem_committed':
                _check(boot.lock.acquire(timeout=dep._budget(limit)))
                try:
                    _check(boot is self.activation and boot.state=='active'
                           and boot.software is self.local and self.stage==pending)
                    dep._budget(limit)
                    self.stage='redeemed'
                    return result
                finally:
                    boot.lock.release()
            self.stage = {'reserve':'reserved','redeem':'redeemed','cancel':'cancelled'}[op]
            if op=='reserve':
                self.proof = self.reserved = result
            return result

    def reserve(self,body,end):
        return self._issue('reserve',body,None,end)

    def redeem(self,body,proof,end):
        return self._issue('redeem',body,proof,end)

    def cancel(self,body,end):
        return self._issue('cancel',body,None,end)
