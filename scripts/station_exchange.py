"""Private static link inputs. Never import, execute or discover an endpoint."""
from dataclasses import dataclass
from pathlib import Path
import re
import stat
import struct
import subprocess
import time

from scripts.build_station_host import _file, _stage
from scripts.observer_issuer import _compatible
from workbench import station_deployment as dep


# Build input pin, not a new runtime approval. Only the reviewed private
# checkout may select an object for an already approved policy tuple.
_OBJECTS = frozenset()  # (release verifier digest, station scope, object SHA256)
_ENV = {'PATH':'/usr/bin:/bin', 'LC_ALL':'C'}


def _require(ok):
    if not ok:
        raise ValueError('station_exchange_input')


def _literal(data):
    # No textual interpolation of C directives, escapes or line endings.
    _require(data and b'\0' not in data)
    return '"' + ''.join('\\%03o' % n for n in data) + '"'


def _symbols(path):
    result = subprocess.run(['/usr/bin/nm','-gUj',path], env=_ENV, check=True,
                            capture_output=True, timeout=10)
    return result.stdout.splitlines()


def _object(path):
    # Thin MH_OBJECT, not a dynamic library, archive, universal slice,
    # LLVM input, linker response file or path selected by the operator.
    with path.open('rb') as f:
        header = f.read(16)
    _require(len(header)==16 and struct.unpack('<IIII',header) ==
             (0xfeedfacf,0x100000c,0,1))
    _require(_symbols(path)==[b'_WB_AUTHENTICATED_EXCHANGE'])
    listing = subprocess.run(['/usr/bin/nm','-gU',path],env=_ENV,check=True,
                             capture_output=True,timeout=10).stdout
    _require(listing.strip().endswith(b' T _WB_AUTHENTICATED_EXCHANGE'))


@dataclass(frozen=True, repr=False)
class _Link:
    inputs: dict
    header: bytes
    endpoint: bytes
    policy_source: str

    def stage(self, tmp):
        obj = tmp/'exchange.o'
        header = tmp/'wb_enrollment_data.h'
        staged = {obj:_stage(obj,self.endpoint),header:_stage(header,self.header)}
        self.check_inputs(tmp,staged)
        _object(obj)
        self.check_inputs(tmp,staged)
        return ['-DWB_STATIC_EXCHANGE','-Wl,-no_adhoc_codesign',str(obj)], staged

    def check_inputs(self, tmp, staged):
        _require(set(staged)=={tmp/'exchange.o',tmp/'wb_enrollment_data.h'}
                 and all(_file(p)==stamp for p,stamp in staged.items())
                 and all(_file(p)==stamp for p,stamp in self.inputs.items())
                 and staged[tmp/'exchange.o'][0]==dep._sha(self.endpoint)
                 and staged[tmp/'wb_enrollment_data.h'][0]==dep._sha(self.header))

    def check(self, tmp, image, payload, staged):
        self.check_inputs(tmp,staged)
        _require(_file(payload/'workbench/station_deployment.py')[0]==self.policy_source)
        symbols = _symbols(image)
        for name in (b'_WB_AUTHENTICATED_EXCHANGE',b'_WBConfirmRedemption',b'_WBEnrolledAuthority'):
            _require(symbols.count(name)==1)
        commands = subprocess.run(['/usr/bin/otool','-l',image],env=_ENV,check=True,
                                  capture_output=True,timeout=10).stdout
        _require(b'LC_CODE_SIGNATURE' not in commands and b'LC_MAIN' in commands)
        self.check_inputs(tmp,staged)


def prepare(root):
    if not dep._RELEASE_POLICY:
        raise ValueError('station_exchange_release_policy_missing')
    if not _OBJECTS:
        raise ValueError('station_exchange_object_pin_missing')
    _require(stat.S_ISDIR(root.lstat().st_mode) and not root.lstat().st_mode & 0o022)
    inputs = {}

    def read(name, limit):
        path = root/name
        _require(0 < path.lstat().st_size <= limit)
        inputs[path] = _file(path)
        data = path.read_bytes()
        _require(len(data)<=limit and dep._sha(data)==inputs[path][0])
        return data

    resource = read('resource.sha256',64)
    grant = read('grant',640)
    issuer = read('issuer.pem',8192)
    release = read('release.pem',8192)
    _require(re.fullmatch(b'[a-f0-9]{64}',resource) and grant.decode().strip()
             and len(grant.decode())<=160)
    for pem in (issuer,release):
        _require(re.fullmatch(b'-----BEGIN PUBLIC KEY-----\n[A-Za-z0-9+/=\n]+-----END PUBLIC KEY-----\n?',pem))
    scope = dep._sha(dep._encode([*dep._DOMAIN,dep._sha(issuer),resource.decode(),grant.decode()]))
    policy = dep._sha(release),scope
    _require(policy in dep._RELEASE_POLICY)
    endpoint = read('exchange.o',32*1024*1024)
    _require((*policy,dep._sha(endpoint)) in _OBJECTS)
    end = time.monotonic()+10
    der = subprocess.run(['/usr/bin/openssl','pkey','-pubin','-pubout','-outform','DER'],
                         env=_ENV,input=issuer,capture_output=True,check=True,
                         timeout=dep._budget(end)).stdout
    _require(dep._sha(der)!=dep._key_identity(release,end))
    _compatible(der,end)
    header = ''.join('#define WB_'+name+' '+_literal(data)+'\n' for name,data in
                     [('RESOURCE_DIGEST',resource),('GRANT',grant),('ISSUER_PEM',issuer)])
    return _Link(inputs,header.encode('ascii'),endpoint,_file(Path(dep.__file__))[0])
