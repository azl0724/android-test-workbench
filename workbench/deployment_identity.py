"""Immutable final identities, independent of the two frozen executable images."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

from . import station_deployment as dep
from .helper_admission import PACKAGES, _TEST_BASE, _TEST_SIGNER

# Exact monolithic releases from docs/driver-g0-three-component-contract.md.
# The signer belongs to the byte-pinned artifact. It is NOT an observation
# of PackageManager signing lineage, authorization, or runtime ownership.
@dataclass(frozen=True, slots=True)
class Build:
    package: str
    version: int
    sha256: str
    artifact_signer: str


_BUILDS = (
    Build(PACKAGES[0], 285, 'b0dea678506e4a1d98bd003a3c8842ae2ff119e3d17f63c9d657c2d61d9f198d', _TEST_SIGNER),
    Build(PACKAGES[1], 0, _TEST_BASE, _TEST_SIGNER),
    Build(PACKAGES[2], 203, '0f8de773243d45d2ecd05613e4fcce526d674738b1979212cd2cf5e5fe83f871',
          '6d1150ac03787964b71ff149f36ba730b578d90909dd26629d21f3d9a3772edb'),
)

_IMAGES = ('workbench-host','workbench-custody-owner')
_FILES = ('deployment.json','deployment.sig',*_IMAGES)


def require(ok):
    if not ok:
        raise ValueError('deployment_input_mismatch')


def _digest(v,n=64):
    return type(v) is str and re.fullmatch('[0-9a-f]{%d}' % n,v)


def android_set(rows):
    names = (*PACKAGES,'workbench.diagnostics.observer')
    require(type(rows) is list and len(rows)==4)
    for name,row in zip(names,rows):
        require(type(row) is list and len(row)==3 and row[0]==name
                and _digest(row[1]) and _digest(row[2]))
    require(len({row[1] for row in rows})==4
            and rows[0][2]==rows[1][2]==rows[3][2]
            and rows[2][1:]==[_BUILDS[2].sha256,_BUILDS[2].artifact_signer]
            and not {rows[i][1] for i in (0,1,3)} & {b.sha256 for b in _BUILDS})
    return tuple(Build(b.package,b.version,row[1],row[2]) for b,row in zip(_BUILDS,rows))


def _stamp(path):
    s=path.lstat()
    require(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and not s.st_mode & 0o022)
    return (s.st_dev,s.st_ino,s.st_ctime_ns,s.st_mtime_ns,s.st_size)


def _stamps(paths,end):
    result=[]
    for path in paths:
        dep._budget(end)
        result.append(_stamp(path))
    dep._budget(end)
    return tuple(result)


def _measure(path,end,limit=None):
    dep._budget(end)
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as stream:
        require(stat.S_ISREG(os.fstat(fd).st_mode))
        if limit:
            dep._budget(end)
            data=stream.read(limit+1)
            dep._budget(end)
            require(0<len(data)<=limit)
            return data
        h=hashlib.sha256()
        while True:
            dep._budget(end)
            chunk=stream.read(131072)
            if not chunk:return h.hexdigest()
            h.update(chunk)


# Empty in all public builds. Only a reviewed private build may pin a
# development policy. This never retries a failed Apple verification.
_FIRST_DEV = frozenset()


def image(path,end,*,development=False):
    dep._budget(end)
    def code(*args):
        out=subprocess.run(['/usr/bin/codesign',*args,str(path)],capture_output=True,
                           env={'LC_ALL':'C','PATH':'/usr/bin:/bin'},check=True,
                           timeout=dep._budget(end,cap=5))
        return (out.stdout+out.stderr).decode()
    if development:
        identifier=dict(zip(_IMAGES,('org.workbench.first.host','org.workbench.first.owner')))[path.name]
        require(path.lstat().st_uid==os.getuid()==os.geteuid()!=0)
        code('--verify','--strict','--all-architectures','-R=identifier "'+identifier+'"')
    else:
        code('--verify','--strict','--all-architectures','-R=anchor apple generic')
    info=code('-d','--verbose=4')
    cd,=re.findall('^CDHash=([a-f0-9]{40})$',info,re.M)
    if development:
        require('Signature=adhoc' in info.splitlines() and 'Identifier='+identifier in info.splitlines()
                and 'Authority=' not in info)
    else:
        require('Signature=adhoc' not in info and 'Authority=' in info)
    return [path.name,_measure(path,end),cd]


@dataclass(frozen=True,slots=True,repr=False)
class Identity:
    digest: str
    epoch: int
    policy: tuple
    images: tuple
    builds: tuple
    observer: tuple
    paths: tuple
    stamps: tuple
    local_site: object=None

    def current(self,end):
        dep._budget(end)
        if self.local_site is not None:
            from .first_site import Site
            require(type(self.local_site) is Site and self.local_site.final is self)
            self.local_site.commit(end)
        else:
            require(self.policy in dep._RELEASE_POLICY)
        require(_stamps(self.paths,end)==self.stamps)
        dep._budget(end)


def verified(policy,release,public,resource,grant,uid,listener,command,intent,end,
             *,owner=None):
    dep._budget(end)
    # Runtime roots come from each process's own executable, not caller paths.
    executable=Path(sys.executable).resolve(strict=True)
    require(sys.platform=='darwin' and sys.flags.isolated and sys.flags.no_site
            and executable.name==_IMAGES[int(owner is not None)]
            and policy in dep._RELEASE_POLICY and uid==os.getuid()==os.geteuid()
            and policy==(dep._sha(release),dep._sha(dep._encode(
                [*dep._DOMAIN,dep._sha(public),resource,grant])))
            and dep._key_identity(public,end)!=dep._key_identity(release,end))
    dep._budget(end)
    paths=tuple(executable.with_name(name) for name in _FILES)
    stamps=_stamps(paths,end)
    from .mac_guest_preflight import _mapped_image
    dep._budget(end)
    require(_mapped_image(os.getpid(),executable.stat(),end)==os.getpid())
    dep._budget(end)
    data=_measure(paths[0],end,16384)
    signature=_measure(paths[1],end,1024)
    dep._verify(release,data,signature,lambda:dep._budget(end))
    dep._budget(end)
    m=json.loads(data)
    require(type(m) is dict and type(m.get('epoch')) is int and 0<m['epoch']<2**63
            and command in ('run','retest') and _digest(intent)
            and type(m.get('limit')) is int and 0<m['limit']<2**63
            and _digest(m.get('key_ref_digest')) and type(m.get('journal')) is str
            and os.path.isabs(m['journal']))
    if owner is not None:
        tag,limit,journal=owner
        require((dep._sha(tag),limit,journal)==(m['key_ref_digest'],m['limit'],m['journal']))
    builds=android_set(m['android'])
    images=[image(p,end,development=True) if policy in _FIRST_DEV else image(p,end)
            for p in paths[2:]]
    expected=dict(schema='workbench.deployment-inputs/2',epoch=m['epoch'],policy=list(policy),
                  issuer=dep._sha(public),resource=resource,grant=grant,uid=uid,listener=listener,
                  journal=m['journal'],command=command,intent=intent,limit=m['limit'],
                  key_ref_digest=m['key_ref_digest'],mac=images,android=m['android'],
                  runtime=[b.sha256 for b in _BUILDS])
    from .software_boot import manifest
    dep._budget(end)
    manifest(expected,policy,paths[2:],end)
    dep._budget(end)
    require(data==dep._encode(expected))
    identity=Identity(dep._sha(data),m['epoch'],policy,tuple(map(tuple,images)),
                      builds,tuple(m['android'][3]),paths,stamps)
    identity.current(end)
    return identity


def for_host(policy,release,public,resource,grant,command,intent,host_sha,end):
    from .station_exchange import _PEERS
    path,uid=_PEERS[policy[1]]
    identity=verified(policy,release,public,resource,grant,uid,path,command,intent,end)
    require(identity.images[0][1]==host_sha)
    return identity


def selected_identity(channel,end):
    # The sealed Host only receives an identity via its own verified deployment.
    # Detached stock measurements have no deployment and grant no run rights.
    plan=getattr(getattr(channel,'coordinator',None),'plan',None)
    station=getattr(plan,'station',None)
    if type(station) is not dep._Deployment:
        require(dep._NAME not in sys.builtin_module_names)
        return None
    final=station.final
    require(type(final) is Identity and final.policy==station.policy
            and station.issued.locked() and not station.reservation.cancelled)
    final.current(end)
    return final
