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


# Release inputs, not learned on first use. Each digest covers the launcher,
# public verifier, resource and grant together. No enrollment in this release.
_ENROLLMENTS = frozenset()
_NAME = '_workbench_station_v1'
_DOMAIN = ('workbench.protected-session/1','ANDROID-UI-V1-20261201',
           'issue-7','rev1','local-mac','com.pengyou.cloneapp',0)
_INTENT = ('workbench.protected-session/2', *_DOMAIN[1:])


def _encode(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode('ascii')


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _require(ok):
    if not ok:raise ValueError('driver_station_binding')


def _launcher():
    # Only a statically registered CPython built-in from the reviewed host.
    # Never resolve a checkout module, PYTHONPATH package or extension file.
    from .mac_guest_preflight import _mapped_image
    _require(sys.platform=='darwin' and _NAME in sys.builtin_module_names and sys.flags.isolated)
    with Path(sys.executable).resolve(strict=True).open('rb') as stream:
        before=os.fstat(stream.fileno())
        _require(_mapped_image(os.getpid(),before,time.monotonic()+2)==os.getpid())
        image=hashlib.file_digest(stream,'sha256').hexdigest()
        after=os.fstat(stream.fileno())
        _require(before.st_ctime_ns==after.st_ctime_ns and before.st_size==after.st_size
                 and any(image==approved for approved,_ in _ENROLLMENTS))
    spec=BuiltinImporter.find_spec(_NAME)
    _require(spec and spec.origin=='built-in' and spec.loader is BuiltinImporter)
    module=BuiltinImporter.create_module(spec)
    _require(module is not None)
    BuiltinImporter.exec_module(module)
    return image,module


def load(profile):
    if not _ENROLLMENTS:return None
    try:
        # Build the local restrictions from the same snapshot whose digest
        # the launcher must independently authorize, never the mutable CLI.
        raw=_encode(profile)
        profile=json.loads(raw)
        image,host=_launcher()
        resource,grant,public=host.enrollment()
        _require(type(resource) is str and re.fullmatch('[0-9a-f]{64}',resource)
                 and type(grant) is str and 0<len(grant)<=160
                 and type(public) is bytes and len(public)<=8192
                 and public.startswith(b'-----BEGIN PUBLIC KEY-----\n'))
        pin=_sha(_encode([*_DOMAIN,image,_sha(public),resource,grant]))
        _require((image,pin) in _ENROLLMENTS)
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
        return _Deployment(host,resource,grant,public,(image,pin),command,_sha(raw),os.getpid(),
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
            _require(left>0 and self.pid==os.getpid() and self.pin in _ENROLLMENTS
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
        signature=self.host.authorize(body,limit)
        remaining()
        _require(type(signature) is bytes and 0<len(signature)<=1024)
        with tempfile.TemporaryDirectory() as d:
            public=Path(d)/'issuer.pub'
            proof=Path(d)/'activation.sig'
            public.write_bytes(self.public)
            proof.write_bytes(signature)
            result=subprocess.run(['/usr/bin/openssl','dgst','-sha256','-verify',str(public),
                                   '-signature',str(proof)],input=body,env={'LC_ALL':'C'},
                                  stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                  timeout=remaining(),close_fds=True)
            _require(result.returncode==0)
        with lease._claim_lock(limit,time.monotonic):
            lease.check_station()
            remaining()
            # Only the same launcher can exchange this exact signed intent
            # for its own ticket. Never accept a caller-supplied ticket.
            ticket=self.host.activate(body,signature,limit)
            lease.check_station()
            remaining()
            _require(ticket is not None)
            return ticket

    def revoke_reservation(self,resource,key,end):
        _require(self.pid==os.getpid() and resource==self.resource)
        if not self.issued.locked():return True
        return self.host.revoke_reservation(resource,key,self.nonce,end)
