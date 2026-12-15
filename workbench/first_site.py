"""Foreground single-operator session. Only the separately built first host.

The operator reviews one installed set and one intent, not an arbitrary
signing request. No hardware claim, delegated listener or mode negotiation.
"""
from pathlib import Path
import json
import os
import secrets
import sys
import threading
import time

from . import station_deployment as dep
from .deployment_identity import Identity, _stamps, android_set
from .device_lease import DeviceLease


def require(ok):
    if not ok:
        raise ValueError('local_first_unconfirmed')


def enabled():
    if 'workbench._mac_attended' not in sys.builtin_module_names:
        return False
    from . import _mac_attended
    return hasattr(_mac_attended,'_first_issue')


def observer_check(row):
    from .deployment_identity import _digest
    require(len(row)==3 and row[0]=='workbench.diagnostics.observer' and _digest(row[1]))
    # Same bounded shell-v2 read as baseline. No second measurement slot.
    # One immutable base, no split paths. Only a hexadecimal digest is interpolated.
    return r"""
p=workbench.diagnostics.observer
before=$(cmd package path --user 0 "$p") || exit 66
file=${before#package:}
case "$file" in *[!a-zA-Z0-9_./=~-]*) exit 67;; esac
case "$file" in /data/app/*/workbench.diagnostics.observer-*/base.apk) ;; *) exit 67;; esac
[ -f "$file" ] && [ ! -L "$file" ] || exit 68
sum=$(sha256sum < "$file") || exit 69
[ "${sum%% *}" = 'OBSERVER_DIGEST' ] || exit 70
after=$(cmd package path --user 0 "$p") && [ "$after" = "$before" ] || exit 71
""".replace('OBSERVER_DIGEST',row[1])


def prepare_site(profile):
    from . import local_operator as op
    from .driver_session import once_intent, session_inputs
    from .software_boot import pem
    import base64
    require(enabled() and not dep._RELEASE_POLICY and profile.get('_initial_only') is True)
    end=time.monotonic()+10
    host=Path(sys.executable).resolve(strict=True)
    root=host.parent/'first-session'
    if not root.is_dir():
        raise ValueError('first_site_registration_missing')
    for directory in (host.parent,root):
        DeviceLease.private(directory.lstat(),directory=True)
    names=('CONFIG','JOURNAL','RECEIPT','PROFILE','TASK','issuer.pem','current.json')
    paths=tuple(root/name for name in names)+(host,)
    stamps=_stamps(paths,end)
    binding=op.source(*paths[:3],initial=True)
    original,intent=op.inputs(binding,*paths[3:5])
    limits=original['_invocation']['limits']
    require(intent==once_intent(profile,limits) and dep._encode(profile)==dep._encode(original))
    public=op._private(paths[5],8192)
    point=base64.b64decode(b''.join(public.splitlines()[1:-1]),validate=True)[-65:]
    require(pem(point)==public)
    raw=op._private(paths[6],8192)
    row=json.loads(raw)
    image=dep._image(end)
    require(type(row) is list and len(row)==8 and raw==dep._encode(row) and
            row[:6]==['workbench.foreground-site/1',image,binding[0],binding[2],intent,dep._sha(public)]
            and type(row[6]) is int and 0<row[6]<2**63)
    builds=android_set(row[7])
    owner=Site()
    digest=dep._sha(raw)
    policy=('foreground-only',digest)
    owner.final=Identity(digest,row[6],policy,(),builds,tuple(row[7][-1]),paths,stamps,owner)
    owner.point=point
    owner.final.current(end)
    caps=session_inputs(original,limits)[2]
    return dep._Deployment(owner,binding[0],binding[2],public,(image,digest),policy,owner,
        'run',intent,os.getpid(),final=owner.final,observed_caps=dep._sha(dep._encode(caps)),
        initial_only=True)


class Site:
    def __init__(self):
        self.uid=os.getuid()
        self.pid=os.getpid()
        self.once=threading.Lock()
        self.channel=threading.Lock()
        self.stop=threading.Event()
        self.plan=self.raw=self.ticket=None

    def commit(self,end):
        require(self.pid==os.getpid() and self.uid==os.getuid()==os.geteuid()
                and enabled() and not self.stop.is_set())
        dep._budget(end)

    def confirm(self,profile,plan):
        from .local_operator import _confirm
        require(plan.host is self and plan.final is self.final and plan.initial_only
                and self.plan is None and dep._sha(dep._encode(profile))==plan.intent)
        self.final.current(time.monotonic()+2)
        _confirm(profile,self.final,plan.intent)
        self.final.current(time.monotonic()+2)
        self.plan=plan
        self.end=time.monotonic()+60

    def _live(self,end):
        self.final.current(end)
        self.lease.check_station()
        require(self.key==self.lease.verification_key and self.lease.acquired and
                not self.lease.finished and not self.plan.reservation.cancelled
                and time.monotonic()<min(end,self.end))

    def _issue(self,channel,ttl,expected,end):
        from . import _mac_attended
        # Reservation owns the lease mutex. During the first inventory the
        # caller already holds verification_claim while awaiting this worker.
        # Fence that proof on the original selection and BOTH generations.
        ticket=self.ticket
        def fence():
            if not channel:
                require(ticket is None and ttl==0)
                return self.lease._claim_lock(end,time.monotonic)
            require(ticket is not None and ticket is self.ticket and ticket._lease is self.lease
                    and ticket.raw is self.raw and ticket._reading and ticket.reads==0
                    and ticket.observer_pending and not ticket.observer_close.locked())
            return ticket._evidence(end)
        def validate():
            self._live(end)
            if channel:
                require(ticket.observer_pending and not ticket.observer_close.locked()
                        and ticket.raw.generation is ticket.generation is self.raw.origin)
                ticket.bootstrap.check(*ticket.first,end)
        with fence(), self.plan.reservation.decision:
            validate()
            signature=_mac_attended._first_issue(self.point,self.commitments,channel,ttl)
        dep._verify(self.plan.public,expected,signature,lambda:dep._budget(end))
        with fence(), self.plan.reservation.decision:
            validate()
            return signature

    def reserve(self,plan,lease,end):
        from .station_exchange import _BoundReservation
        from .station_runtime import IssuedTicket, _activation_frame
        require(plan is self.plan and plan.resource==lease.key and self.once.acquire(False))
        state=plan.reservation
        limit=min(min(self.end,end)-dep.CLEANUP_SECONDS,time.monotonic()+10)
        with lease._claim_lock(limit,time.monotonic), state.decision:
            require(not state.cancelled and state.owner is None and lease.verification_key)
            self.lease,self.key=lease,lease.verification_key
            state.owner,state.key,state.calling=plan,self.key,True
            identity=['workbench.held-lease/1',*lease.bind_station()]
            self._live(limit)
        # All downstream deadlines derive from the same absolute bound.
        require(end<=self.end and time.monotonic()<limit)
        row=[*dep._INTENT,plan.pin[1],plan.resource,plan.grant,'run',plan.intent,
             self.pid,self.key,plan.nonce,int(limit*1e9),int(end*1e9),identity]
        body=dep._encode(row)
        # A local reservation nonce, not a signature. Only the native
        # redemption and transport proofs are signatures.
        reservation=secrets.token_bytes(32)
        values=[dep._sha(body),dep._sha(reservation)]
        self.commitments=bytes.fromhex(''.join(values))
        with lease.verification_claim('foreground:'+self.key,values[0],limit,time.monotonic):
            self._live(limit)
        ack=self._issue(b'',0,dep._encode(['workbench.custody-ack/1','redeem',*values]),limit)
        with lease._claim_lock(limit,time.monotonic),state.decision:
            self._live(limit)
            raw=self.raw=_BoundReservation(plan,body,reservation,row)
            raw.boot,raw.attest=secrets.token_bytes(32),self.attest
            raw.generation.attach_sender(lambda:self._live(end),limit)
            ticket=self.ticket=IssuedTicket(raw,self.key,lease.key,row[16],identity,
                activation=_activation_frame(body,reservation,ack),original=raw.origin)
            ticket.check_delivery(limit)
            require(plan.issued.acquire(False))
            return ticket

    def check_ticket(self,plan,ticket,end):
        require(self.plan is plan and self.ticket is ticket and ticket.raw is self.raw
                and ticket.generation is self.raw.origin and self.raw.admitted
                and plan.issued.locked() and self.raw.key==self.key)
        self._live(end)

    def attest(self,hello,reply,end):
        from .carrier import _DOMAIN
        self.check_ticket(self.plan,self.ticket,end)
        require(len(hello)==201 and len(reply)==97 and self.channel.acquire(False)
                and hello[:104]==self.commitments[:32]+bytes.fromhex(self.final.digest)
                    +self.final.epoch.to_bytes(8,'big')+self.raw.boot)
        digest=bytes.fromhex(dep._sha(_DOMAIN+hello+reply))
        require(digest==self.raw.port.channel.digest)
        ttl=int(min(self.end,self.raw.end)*1e9)-time.monotonic_ns()
        require(0<ttl<=60_000_000_000)
        frame=b'WBLA1'+digest+self.commitments+ttl.to_bytes(8,'big')
        return frame+self._issue(digest,ttl,frame,end)

    def revoke_reservation(self,resource,key,nonce,end):
        require(self.plan is not None and (resource,key,nonce)==
                (self.plan.resource,self.key,self.plan.nonce))
        receipt=dep._local_cancel(resource,key,nonce,end)
        require(receipt is not None)
        self.stop.set()
        if self.raw is not None:
            self.raw.withdraw()
            if not self.raw.origin.revoke_until(end):
                return False
        return time.monotonic()<end
