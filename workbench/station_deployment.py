"""In-process handoff from an independently approved macOS launcher.

No plugin discovery, key installation, endpoint or command-line overrides.
A package-presence receipt is not a protected-session signature.
"""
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


def _custody_call(operation, fn, lease, body, limit, *args):
    # Only the embedded launcher crosses this synchronous boundary. Neither
    # the signed byte string nor an inherited descriptor is a live lease.
    _require(not hasattr(_dispatch,'current'))
    try:
        _dispatch.current=(operation,lease,body,limit)
        return fn(body,*args,limit)
    finally:
        del _dispatch.current


def _check_dispatch(operation, body, limit, claim):
    from .device_lease import DeviceLease
    current=getattr(_dispatch,'current',None)
    _require(current is not None and current[0]==operation and current[2] is body
             and current[3]==limit and type(current[1]) is DeviceLease)
    lease=current[1]
    with lease._claim_lock(limit,time.monotonic):
        _require(lease.acquired and not lease.finished and lease.key==claim[8]
                 and lease.verification_key==claim[13]
                 and claim[17]==['workbench.held-lease/1',*lease.bind_station()]
                 and time.monotonic()<limit)


def _encode(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode('ascii')


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _require(ok):
    if not ok:raise ValueError('driver_station_binding')


def _image():
    from .mac_guest_preflight import _mapped_image
    _require(sys.platform=='darwin' and sys.flags.isolated and sys.flags.no_site
             and {_NAME, _RELEASE_NAME} <= set(sys.builtin_module_names))
    with Path(sys.executable).resolve(strict=True).open('rb') as stream:
        before=os.fstat(stream.fileno())
        _require(_mapped_image(os.getpid(),before,time.monotonic()+2)==os.getpid())
        image=hashlib.file_digest(stream,'sha256').hexdigest()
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


def _key_identity(public):
    # Distinct PEM encodings of one key do not separate issuer roles.
    result=subprocess.run(['/usr/bin/openssl','pkey','-pubin','-pubout','-outform','DER'],
                          input=public,env={'LC_ALL':'C'},stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,timeout=2,close_fds=True)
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


def _launcher():
    # Read a pre-existing release approval. This is not a signing challenge:
    # no measured image, invocation, lease or device data goes to this reader.
    image=_image()
    proof=_builtin(_RELEASE_NAME).approval()
    _require(type(proof) is tuple and len(proof)==4)
    public,scope,pin,signature=proof
    _require(type(public) is bytes and len(public)<=8192
             and public.startswith(b'-----BEGIN PUBLIC KEY-----\n')
             and all(type(v) is str and re.fullmatch('[0-9a-f]{64}',v)
                     for v in (image,scope,pin)))
    policy=(_sha(public),scope)
    _require(policy in _RELEASE_POLICY)
    _verify(public,_encode([*_RELEASE,*policy,image,pin]),signature,lambda: 2)
    # The station is not initialized until the measured final image is approved.
    _require(_image()==image and policy in _RELEASE_POLICY)
    return image,pin,policy,_key_identity(public),_builtin(_NAME)


def _enrollment():
    image,approved,policy,release_key,host=_launcher()
    resource,grant,public=host.enrollment()
    _require(type(resource) is str and re.fullmatch('[0-9a-f]{64}',resource)
             and type(grant) is str and grant.strip() and len(grant)<=160
             and type(public) is bytes and len(public)<=8192
             and public.startswith(b'-----BEGIN PUBLIC KEY-----\n'))
    pin=_sha(_encode([*_DOMAIN,image,_sha(public),resource,grant]))
    scope=_sha(_encode([*_DOMAIN,_sha(public),resource,grant]))
    _require(scope==policy[1] and pin==approved and release_key!=_key_identity(public))
    return resource,grant,public,image,pin,policy,host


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
        try:_enrollment()
        except Exception:pass
        else:status='enrollment_verified'
    return dict(release_envelope=envelope if status=='blocked' else 'verified',
                release_policy=policy,station_builtin=station,custodian_linked=custody,status=status)


def load(profile):
    if not _RELEASE_POLICY:return None
    try:
        # Build the local restrictions from the same snapshot whose digest
        # the launcher must independently authorize, never the mutable CLI.
        raw=_encode(profile)
        profile=json.loads(raw)
        resource,grant,public,image,pin,policy,host=_enrollment()
        _require(resource==_sha(profile['serial'].encode()) and grant==profile['authorization_ref'])
        command=profile['_invocation']['command']
        _require(command in ('run','retest') and profile['schema']=='android-ui-device/1'
                 and profile['package']==_DOMAIN[-2] and profile['data_scope']=='read_only'
                 and re.fullmatch('[0-9a-f]{64}',profile['_task_digest']))
        observed=profile.get('_observed_home') is True
        caps_digest=None
        if observed:
            from .ui_profile import policy_capabilities
            caps_digest=_sha(_encode(policy_capabilities(profile['serial'],profile['package'],
                                                         profile['activity'],profile['system_port'])))
        return _Deployment(host,resource,grant,public,(image,pin),policy,command,_sha(raw),os.getpid(),
                           navigation=_navigation(profile),observed_caps=caps_digest)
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


@dataclass(frozen=True,slots=True,repr=False)
class _Deployment:
    host: object
    resource: str
    grant: str
    public: bytes
    pin: tuple
    policy: tuple
    command: str
    intent: str
    pid: int
    navigation: tuple=()
    observed_caps: str | None=None
    nonce: str=field(default_factory=lambda:secrets.token_hex(32))
    issued: threading.Lock=field(default_factory=threading.Lock,compare=False)

    def reserve(self,lease,end):
        key=lease.verification_key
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
        _require(self.issued.acquire(blocking=False))
        signature=_custody_call('issue',self.host.authorize,lease,body,limit)
        remaining()
        _verify(self.public,body,signature,remaining)
        with lease._claim_lock(limit,time.monotonic):
            lease.check_station()
            remaining()
            # Only the same launcher can exchange this exact signed intent
            # for its own ticket. Never accept a caller-supplied ticket.
            ticket=_custody_call('redeem',self.host.activate,lease,body,limit,signature)
            lease.check_station()
            remaining()
            _require(ticket is not None)
            return ticket

    def revoke_reservation(self,resource,key,end):
        _require(self.pid==os.getpid() and resource==self.resource)
        if not self.issued.locked():return True
        return self.host.revoke_reservation(resource,key,self.nonce,end)
