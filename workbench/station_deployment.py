"""In-process handoff from an independently approved macOS launcher.

No plugin discovery, key installation, endpoint or command-line overrides.
A package-presence receipt is not a protected-session signature.
"""
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
from importlib.machinery import BuiltinImporter
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time


# Upper bound of the dedicated custody_owner.m process, never a grant.
OWNER_SECONDS = 90
CLEANUP_SECONDS = 5


def check_task_budget(seconds):
    if not CLEANUP_SECONDS < seconds < OWNER_SECONDS:
        raise ValueError(
            f'driver_owner_budget_incompatible: task limits.max_seconds={seconds}; '
            f'require {CLEANUP_SECONDS} < total < {OWNER_SECONDS} including setup and '
            f'{CLEANUP_SECONDS}s cleanup; use a separately approved short task (e.g. 60s)')


# Immutable private build input: (release verifier digest, station scope digest).
# Neither includes the as-yet-unbuilt executable. No public enrollment.
_RELEASE_POLICY = frozenset()
_RELEASE_NAME = '_workbench_release_v1'
_NAME = '_workbench_station_v1'
_DOMAIN = ('workbench.protected-session/1','ANDROID-UI-V1-20261201',
           'issue-7','rev1','local-mac','com.pengyou.cloneapp',0)
_INTENT = ('workbench.protected-session/2', *_DOMAIN[1:])
_RELEASE = ('workbench.station-release/1', *_DOMAIN[1:])
_dispatch = threading.local()


def _custody_call(operation, fn, lease, body, limit, plan, *args):
    # Only the embedded launcher crosses this synchronous boundary. Neither
    # the signed byte string nor an inherited descriptor is a live lease.
    _require(not hasattr(_dispatch,'current'))
    try:
        _dispatch.current=(operation,lease,body,limit,plan)
        return fn(body,*args,limit)
    finally:
        del _dispatch.current


@contextmanager
def _check_dispatch(operation, body, limit, claim, enrollment=None):
    from .device_lease import DeviceLease
    current=getattr(_dispatch,'current',None)
    _require(current is not None and current[0]==operation and current[2] is body
             and current[3]==limit and type(current[1]) is DeviceLease)
    lease,plan=current[1],current[4]
    if enrollment is not None:
        _require(enrollment==(plan.resource,plan.grant,plan.public,*plan.pin,plan.policy,plan.release))
    with lease._claim_lock(limit,time.monotonic):
        _require(lease.acquired and not lease.finished and lease.key==claim[8]
                 and lease.verification_key==claim[13]
                 and claim[17]==['workbench.held-lease/1',*lease.bind_station()]
                 and time.monotonic()<limit)
        with plan.reservation.lock:
            if enrollment is not None:
                plan.release.commit(limit)
                plan.final.current(limit)
            # Commit only local state here; no provider I/O under decision.
            with plan.reservation.decision:
                _require(not plan.reservation.cancelled and plan.reservation.key==claim[13]
                         and plan.policy in _RELEASE_POLICY and time.monotonic()<limit)
                yield lease


def _encode(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode('ascii')


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _require(ok):
    if not ok:raise ValueError('driver_station_binding')


def _budget(end, cap=2):
    if end is None:return cap
    left=end-time.monotonic()
    _require(left>0)
    return min(left,cap)


def _image(end=None):
    _budget(end)
    from .mac_guest_preflight import _mapped_image
    _require(sys.platform=='darwin' and sys.flags.isolated and sys.flags.no_site
             and {_NAME, _RELEASE_NAME} <= set(sys.builtin_module_names))
    with Path(sys.executable).resolve(strict=True).open('rb') as stream:
        before=os.fstat(stream.fileno())
        _budget(end)
        cutoff=time.monotonic()+2
        _require(_mapped_image(os.getpid(),before,min(cutoff,end) if end is not None
                               else cutoff)==os.getpid())
        digest=hashlib.sha256()
        while True:
            _budget(end)
            chunk=stream.read(131072)
            if not chunk:break
            digest.update(chunk)
        image=digest.hexdigest()
        after=os.fstat(stream.fileno())
        _require(before.st_ctime_ns==after.st_ctime_ns and before.st_size==after.st_size)
    return image


def _builtin(name):
    _require(name in (_NAME, _RELEASE_NAME) and name in sys.builtin_module_names)
    spec=BuiltinImporter.find_spec(name)
    _require(spec and spec.origin=='built-in' and spec.loader is BuiltinImporter)
    module=BuiltinImporter.create_module(spec)
    _require(module is not None)
    BuiltinImporter.exec_module(module)
    return module


def _key_identity(public,end=None):
    # Distinct PEM encodings of one key do not separate issuer roles.
    result=subprocess.run(['/usr/bin/openssl','pkey','-pubin','-pubout','-outform','DER'],
                          input=public,env={'LC_ALL':'C'},stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,timeout=_budget(end),close_fds=True)
    _budget(end)
    _require(result.returncode==0 and result.stdout)
    return _sha(result.stdout)


def _verify(public, body, signature, remaining):
    _require(type(signature) is bytes and 0<len(signature)<=1024)
    with tempfile.TemporaryDirectory() as d:
        key=Path(d)/'verifier.pub'
        proof=Path(d)/'proof.sig'
        key.write_bytes(public)
        proof.write_bytes(signature)
        result=subprocess.run(['/usr/bin/openssl','dgst','-sha256','-verify',str(key),
                               '-signature',str(proof)],input=body,env={'LC_ALL':'C'},
                              stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                              timeout=remaining(),close_fds=True)
        _require(result.returncode==0)


def _release_paths():
    image=Path(sys.executable).resolve(strict=True)
    return image,image.with_name('station-release.v1')


def _files(end=None):
    # A byte-identical replacement is a new deployment too. These are
    # continuity checks, never a substitute for either signature or mapping.
    result=[]
    _budget(end)
    try:
        for path in _release_paths():
            _budget(end)
            s=path.lstat()
            result.append((s.st_dev,s.st_ino,s.st_ctime_ns,s.st_mtime_ns,s.st_size))
    except OSError:
        raise ValueError('driver_station_binding') from None
    _budget(end)
    return tuple(result)


@dataclass(frozen=True,slots=True,repr=False)
class _ReleaseGeneration:
    files: tuple
    proof: tuple

    def commit(self,end):
        # No openssl/conversion or provider lookup after the final fence.
        _budget(end)
        _require(_builtin(_RELEASE_NAME).approval()==self.proof)
        _budget(end)
        _require(_files(end)==self.files)
        _budget(end)


def _launcher(end=None):
    # Read a pre-existing release approval. This is not a signing challenge:
    # no measured image, invocation, lease or device data goes to this reader.
    _budget(end)
    files=_files(end)
    _budget(end)
    image=_image(end)
    _budget(end)
    proof=_builtin(_RELEASE_NAME).approval()
    _budget(end)
    _require(type(proof) is tuple and len(proof)==4)
    public,scope,pin,signature=proof
    _require(type(public) is bytes and len(public)<=8192
             and public.startswith(b'-----BEGIN PUBLIC KEY-----\n')
             and all(type(v) is str and re.fullmatch('[0-9a-f]{64}',v)
                     for v in (image,scope,pin)))
    policy=(_sha(public),scope)
    _require(policy in _RELEASE_POLICY)
    _verify(public,_encode([*_RELEASE,*policy,image,pin]),signature,lambda: _budget(end))
    _budget(end)
    # The station is not initialized until the measured final image is approved.
    _require(_image(end)==image and policy in _RELEASE_POLICY)
    _budget(end)
    key=_key_identity(public,end)
    _budget(end)
    generation=_ReleaseGeneration(files,proof)
    generation.commit(end)
    return image,pin,policy,key,generation,_builtin(_NAME)


def _enrollment(end=None):
    image,approved,policy,release_key,generation,host=_launcher(end)
    _budget(end)
    resource,grant,public=host.enrollment()
    _budget(end)
    _require(type(resource) is str and re.fullmatch('[0-9a-f]{64}',resource)
             and type(grant) is str and grant.strip() and len(grant)<=160
             and type(public) is bytes and len(public)<=8192
             and public.startswith(b'-----BEGIN PUBLIC KEY-----\n'))
    pin=_sha(_encode([*_DOMAIN,image,_sha(public),resource,grant]))
    scope=_sha(_encode([*_DOMAIN,_sha(public),resource,grant]))
    _require(scope==policy[1] and pin==approved and release_key!=_key_identity(public,end))
    _budget(end)
    # Conversion may block. Reconfirm the mapping and the exact signed
    # generation, not just the previously derived scope digest.
    _require(_image(end)==image and policy in _RELEASE_POLICY)
    generation.commit(end)
    return resource,grant,public,image,pin,policy,generation,host


def deployment_preflight():
    """Release and enrollment only. No task data, lease, signing or activation."""
    try:
        _builtin(_RELEASE_NAME).approval()
    except FileNotFoundError:
        envelope='missing'
    except Exception:
        envelope='invalid'
    else:
        envelope='present_unverified'
    station=_NAME in sys.builtin_module_names
    custody=station and _builtin(_NAME).custodian_linked() is True
    policy=bool(_RELEASE_POLICY)
    status='blocked'
    if envelope=='present_unverified' and custody and policy:
        try:
            _,grant,public,_,_,key,generation,_=_enrollment()
            from .software_boot import enrolled, READER
            enrolled(key,grant,public,generation.proof[0],time.monotonic()+2,
                     reader=grant.startswith(READER))
            generation.commit(None)
        except Exception:pass
        else:status='reader_only' if grant.startswith(READER) else 'enrollment_verified'
    return dict(release_envelope=envelope if status=='blocked' else 'verified',
                release_policy=policy,station_builtin=station,custodian_linked=custody,status=status)


def load(profile, *, end=None):
    if not _RELEASE_POLICY:return None
    def cutoff(seconds):
        # Step caps may shorten, never renew, the caller's absolute budget.
        now=time.monotonic()
        if end is None:return now+seconds
        _require(now<end)
        return min(end,now+seconds)
    try:
        _budget(end)
        # Build the local restrictions from the same snapshot whose digest
        # the launcher must independently authorize, never the mutable CLI.
        raw=_encode(profile)
        profile=json.loads(raw)
        _budget(end)
        resource,grant,public,image,pin,policy,generation,host=_enrollment(end)
        _budget(end)
        _require(resource==_sha(profile['serial'].encode()) and grant==profile['authorization_ref'])
        command=profile['_invocation']['command']
        from .software_boot import enrolled
        software=enrolled(policy,grant,public,generation.proof[0],cutoff(2))
        _budget(end)
        initial=profile.get('_initial_only') is True
        _require(not initial or software)
        if software:
            from .driver_session import once_intent
            _require(once_intent(profile,profile['_invocation']['limits'])==_sha(raw))
        _require(command in ('run','retest') and profile['schema']=='android-ui-device/1'
                 and profile['package']==_DOMAIN[-2] and profile['data_scope']=='read_only'
                 and re.fullmatch('[0-9a-f]{64}',profile['_task_digest']))
        observed=profile.get('_observed_home') is True
        caps_digest=None
        if observed or initial:
            from .ui_profile import policy_capabilities
            caps_digest=_sha(_encode(policy_capabilities(profile['serial'],profile['package'],
                                                         profile['activity'],profile['system_port'])))
        from .deployment_identity import for_host
        final=for_host(policy,generation.proof[0],public,resource,grant,command,_sha(raw),image,
                       cutoff(10))
        _budget(end)
        generation.commit(end)
        _budget(end)
        final.current(end)
        _budget(end)
        plan=_Deployment(host,resource,grant,public,(image,pin),policy,generation,command,_sha(raw),os.getpid(),
                           final=final,navigation=_navigation(profile),observed_caps=caps_digest,
                           initial_only=initial)
        _budget(end)
        return plan
    except Exception:
        raise ValueError('driver_station_enrollment_unverified') from None


def _navigation(profile):
    operations=profile.get('allowed_operations',[])
    if not isinstance(operations,list) or not {'observe','navigate','back'} <= set(operations):
        return ()
    def selector(pair):
        _require(type(pair) is list and len(pair)==2 and pair[0] in ('resource-id','text','content-desc')
                 and type(pair[1]) is str and 0<len(pair[1])<=200)
        return tuple(pair)
    choices=profile['navigation']
    _require(type(choices) is list and len(choices)<=100)
    return selector(profile['home_anchor']),tuple(map(selector,choices))


class _CancelDeferred(TimeoutError):
    """Only a pre-dispatch lock timeout; no native cancellation was attempted."""


@dataclass(slots=True,repr=False)
class _Cancellation:
    end: float
    final: object=None
    done: threading.Event=field(default_factory=threading.Event)
    settled: threading.Event=field(default_factory=threading.Event)
    local: bool=False
    confirmed: bool=False
    deferred: bool=False

    def join(self,end):
        # A submitted or opaque call keeps its original response budget.
        left=min(end,self.end)-time.monotonic()
        if 0<left<=threading.TIMEOUT_MAX and self.done.wait(left):
            return time.monotonic()<end
        # Only the local station can identify a still-pending drain. Give
        # that decision (not the provider call) the joiner's own budget.
        if self.local:
            left=end-time.monotonic()
            if 0<left<=threading.TIMEOUT_MAX:self.settled.wait(left)
        return self.done.is_set() and time.monotonic()<end


def _local_cancel(resource,key,nonce,end):
    current=getattr(_dispatch,'cancel',None)
    if current is None:return None
    identity,receipt=current
    _require(identity==(resource,key,nonce) and receipt.end==end)
    receipt.local=True
    return receipt


class _Reservation:
    def __init__(self):
        self.lock=threading.Lock()
        self.decision=threading.Lock()
        self.owner=None
        self.key=None
        self.cancelled=False
        self.cancellation=None
        self.calling=False


@dataclass(frozen=True,slots=True,repr=False)
class _Deployment:
    host: object
    resource: str
    grant: str
    public: bytes
    pin: tuple
    policy: tuple
    release: _ReleaseGeneration
    command: str
    intent: str
    pid: int
    final: object=None
    navigation: tuple=()
    observed_caps: str | None=None
    initial_only: bool=False
    nonce: str=field(default_factory=lambda:secrets.token_hex(32))
    reservation: _Reservation=field(default_factory=_Reservation,compare=False)
    # The owned Appium child checks this separate one-way delivery marker.
    # A pending reservation is never sufficient to launch.
    issued: threading.Lock=field(default_factory=threading.Lock,compare=False)

    def reserve(self,lease,end):
        from .first_site import Site
        if type(getattr(self,'host',None)) is Site:
            return self.host.reserve(self,lease,end)
        from .station_runtime import IssuedTicket
        key=lease.verification_key
        state=self.reservation
        with state.decision:
            _require(self.pid==os.getpid() and lease.key==self.resource and type(key) is str
                     and not state.cancelled)
            if state.key is not None:
                raise ValueError('verification_already_reserved_or_unknown')
            state.owner,state.key=self,key
        limit=min(end,time.monotonic()+10)
        def remaining():
            left=limit-time.monotonic()
            _require(left>0 and self.pid==os.getpid() and self.policy in _RELEASE_POLICY
                     and lease.acquired and not lease.finished and lease.key==self.resource
                     and type(key) is str and re.fullmatch('[0-9a-f]{64}',key)
                     and key==lease.verification_key)
            return left
        with lease._claim_lock(limit,time.monotonic):
            remaining()
            identity=lease.bind_station()
        # Admission expires independently of the (also signed) run bound.
        body=_encode([*_INTENT,self.pin[1],self.resource,self.grant,self.command,self.intent,
                      self.pid,key,self.nonce,int(limit*1e9),int(end*1e9),
                      ['workbench.held-lease/1',*identity]])
        # One irreversible intent per lease, even for a lost issuer response.
        with lease.verification_claim('station:'+key,_sha(body),limit,time.monotonic):
            lease.check_station()
            remaining()
        with state.decision:
            _require(not state.cancelled)
            state.calling=True
        signature=_custody_call('issue',self.host.authorize,lease,body,limit,self)
        remaining()
        _verify(self.public,body,signature,remaining)
        with state.decision:
            _require(not state.cancelled)
        with lease._claim_lock(limit,time.monotonic):
            lease.check_station()
            remaining()
            # Only the same launcher can exchange this exact signed intent
            # for its own ticket. Never accept a caller-supplied ticket.
            ticket=_custody_call('redeem',self.host.activate,lease,body,limit,self,signature)
            # Until delivery the coordinator still owns reservation revocation,
            # including a redeemed ticket whose release was withdrawn in flight.
            _require(_image(limit)==self.pin[0])
            lease.check_station()
            remaining()
            with state.lock:
                self.release.commit(limit)
                self.final.current(limit)
                remaining()
                with state.decision:
                    _require(not state.cancelled and ticket is not None and time.monotonic()<limit)
                    if type(ticket) is IssuedTicket:
                        ticket.check_delivery(limit)
                    _require(self.issued.acquire(blocking=False))
                    return ticket

    def revoke_reservation(self,resource,key,end):
        _require(self.pid==os.getpid() and resource==self.resource and type(key) is str)
        state=self.reservation
        # Stop intent is irreversible, even when this caller has no time
        # left to wait for the approval reader or the station.
        with state.decision:
            _require((state.owner is None or state.owner is self) and state.key in (None,key))
            state.owner,state.key=self,key
            state.cancelled=True
        while True:
            with state.decision:
                receipt=state.cancellation
                if receipt is None or (receipt.done.is_set() and receipt.deferred):
                    if time.monotonic()>=end:return False
                    receipt=state.cancellation=_Cancellation(end,final=self.final)
                    calling=state.calling
                    break
                if receipt.done.is_set():return receipt.confirmed
            if not receipt.join(end):return False
        try:
            # The embedded station runs synchronously on this thread. Never
            # send the receipt to the external provider or accept one from it.
            _require(not hasattr(_dispatch,'cancel'))
            try:
                _dispatch.cancel=((resource,key,self.nonce),receipt)
                ok=not calling or self.host.revoke_reservation(resource,key,self.nonce,end) is True
            finally:
                del _dispatch.cancel
            receipt.confirmed=ok and time.monotonic()<end
            return receipt.confirmed
        except _CancelDeferred:
            if not receipt.local or receipt.settled.is_set():raise
            receipt.deferred=True
            return False
        finally:
            receipt.done.set()
            receipt.settled.set()
