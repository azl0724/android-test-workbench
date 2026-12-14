"""Offline private owner job review. No job management, IPC or enrollment."""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import tempfile
import time

if __name__ == '__main__':
    if not (sys.flags.isolated and sys.flags.no_site):
        raise SystemExit('use python3.12 -I -S')
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import build_custody_service as builder
from scripts.build_station_host import _file, _identity, _stage
from workbench import custody_issuer, custody_journal, custody_receiver
from workbench import custody_service, station_deployment, station_exchange

OWNER = 'workbench-custody-owner'
JOB = 'WorkbenchCustody.plist'
REPORT = 'review.json'


def require(ok):
    if not ok:
        raise ValueError('owner_stage_inconsistent')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def _records(key, client, owner, peer, listener):
    # Validate the public portions of the exact Receiver and OwnerIssuer
    # records without constructing a hardware handle or opening the ledger.
    require(type(client) is tuple and len(client)==4 and
            type(owner) is tuple and len(owner)==5 and type(peer) is tuple and len(peer)==2)
    uid, resource, grant, public = client
    release, tag, command, intent, limit = owner
    path, peer_uid = peer
    require(type(uid) is int and type(peer_uid) is int
            and uid==peer_uid==os.getuid()==os.geteuid() and path==listener)
    require(all(custody_receiver._hex(x) for x in (resource,intent))
            and type(grant) is str and grant.strip() and len(grant)<=160)
    require(type(tag) is bytes and 1<=len(tag)<=128 and command in ('run','retest')
            and type(limit) is int and 0<limit<2**63)
    require(all(type(k) is bytes and len(k)<=8192 and
                re.fullmatch(b'-----BEGIN PUBLIC KEY-----\n[A-Za-z0-9+/=\n]+-----END PUBLIC KEY-----\n?',k)
                for k in (release,public)))
    dep = station_deployment
    fields = [digest(public),resource,grant]
    require(key==(digest(release),digest(dep._encode([*dep._DOMAIN,*fields]))))
    custody_issuer._point(public)
    end = time.monotonic()+10
    require(dep._key_identity(public,end)!=dep._key_identity(release,end))
    from workbench.software_boot import enrolled
    if enrolled(key,grant,public,release,end):
        require(command=='run' and limit==60_000_000_000)
    dep._budget(end)


def contract(root):
    # Only use existing sealed tables. No environment, path override, config
    # file or argument can populate them. Presence is NOT approval.
    policy = station_deployment._RELEASE_POLICY
    tables = dict(clients=custody_receiver._CLIENTS, owners=custody_issuer._OWNER,
                  listeners=custody_service._LISTENERS, journals=custody_receiver._JOURNALS)
    peers = station_exchange._PEERS
    require(type(policy) is frozenset and type(peers) is dict
            and all(type(table) is dict for table in tables.values()))
    counts = dict(policies=len(policy), peers=len(peers),
                  **{name:len(table) for name,table in tables.items()})
    if not any(counts.values()):
        # Concrete local rendering for this build only. Never written into
        # the frozen tables. No socket or database is created here.
        return counts, str(root/'review.sock'), None
    require(len(policy)==1 and all(set(table)==policy for table in tables.values()))
    key, = policy
    listener, journal = tables['listeners'][key], tables['journals'][key]
    require(type(key) is tuple and len(key)==2 and
            all(custody_receiver._hex(part) for part in key) and set(peers)=={key[1]})
    for name in (listener, journal):
        require(type(name) is str and name.startswith('/') and not name.startswith('//')
                and '\x00' not in name and os.path.normpath(name)==name and name.isprintable()
                and Path(name).name and not Path(name).is_relative_to(root))
    require(listener!=journal and not journal.startswith(listener+'/')
            and not listener.startswith(journal+'/'))
    require(len(os.fsencode(listener))<104)
    _records(key,tables['clients'][key],tables['owners'][key],peers[key[1]],listener)
    return counts, listener, journal


def job(root, listener):
    require(len(os.fsencode(listener)) < 104)
    image = str(root/OWNER)
    return plistlib.dumps(dict(Label='org.workbench.custody.owner', Disabled=True,
        Program=image, ProgramArguments=[image], KeepAlive=False, RunAtLoad=False,
        Sockets=dict(WorkbenchCustody=dict(SockType='stream', SockPassive=True,
                                          SockPathName=listener, SockPathMode=0o600))))


def _dependencies():
    paths = [builder.MAC/name for name in ('custody_service.h','custody_service.c',
             'custody_owner.m','custody_receiver.c','custody_peer.h','custody_budget.h','local_first_keys.h')]
    paths += [Path(builder.__file__), Path(__file__), builder.ROOT/'scripts/build_station_host.py',
              builder.ROOT/'workbench/station_exchange.py']
    return paths


class _Inputs:
    def __init__(self):
        paths = _dependencies()
        modules = {name:builder.ROOT/'workbench'/(name+'.py') for name in builder.MODULES}
        self.files = {path:_file(path) for path in [*paths,*modules.values()]}
        self.direct = {p.name:self.files[p][0] for p in paths}
        self.frozen = {name:self.files[path][0] for name,path in modules.items()}

    def check(self):
        require(all(_file(path)==stamp for path,stamp in self.files.items()))


class _BuildCopy:
    """Private compiler search tree. No include from the live source directory."""
    def __init__(self, root, inputs):
        self.root, self.inputs, self.files = root, inputs, {}
        root.mkdir(mode=0o700)
        for path,stamp in inputs.files.items():
            target = root/path.relative_to(builder.ROOT)
            target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            raw = path.read_bytes()
            require(digest(raw)==stamp[0] and _file(path)==stamp)
            self.files[target] = _stage(target,raw)
        self.directories = {p.parent:_identity(p.parent.lstat()) for p in self.files}
        for directory in self.directories:
            require(set(directory.iterdir())=={p for p in self.files if p.parent==directory})
        self.check()

    def track(self, path):
        self.files[path] = _file(path)

    def check(self):
        self.inputs.check()
        require(all(_file(path)==stamp for path,stamp in self.files.items()))
        require(all(_identity(path.lstat())==stamp for path,stamp in self.directories.items()))


def snapshot(root, inputs):
    custody_journal._private(root, True)
    counts, listener, journal = contract(root)
    inputs.check()
    owner = root/OWNER
    files = {name:_file(root/name) for name in (OWNER,JOB)}
    for name in files:
        custody_journal._private(root/name)
    require(files[JOB][0]==digest(job(root,listener)))
    def tool(*args):
        return subprocess.run(args, env={'PATH':'/usr/bin:/bin','LC_ALL':'C'},
                              check=True, capture_output=True, timeout=10).stdout
    tool('/usr/bin/plutil','-lint',str(root/JOB))
    commands = tool('/usr/bin/otool','-l',str(owner))
    require(b'LC_MAIN' in commands and b'LC_CODE_SIGNATURE' not in commands)
    names = tool('/usr/bin/nm','-gj',str(owner)).splitlines()
    software = b'_SecKeyCreateRandomKey' in names
    directory_first = b'_SecKeyCreateWithData' in names
    if directory_first:require(software and b'_SecItemCopyMatching' not in names)
    if counts['clients']:
        require(software==next(iter(custody_receiver._CLIENTS.values()))[2].startswith('software-local-test-v2:'))
    for symbol in (b'_WBRunProductOwner',b'_WBRegisterCustodyService',b'_launch_activate_socket'):
        require(names.count(symbol)==1)
    require(files=={name:_file(root/name) for name in files})
    inputs.check()
    report = dict(schema='workbench.owner-stage/2', deployment_allowed=False,
        sha256={name:f[0] for name,f in files.items()}, frozen=inputs.frozen,
        build_inputs=inputs.direct, owner_seconds=station_deployment.OWNER_SECONDS,
        sealed_counts=counts, preview_only=journal is None,
        key_storage='operator_directory' if directory_first else 'keychain',
        socket=dict(name='WorkbenchCustody', family='AF_UNIX', descriptors=1,
                    nonblocking_required=True, runtime_verified=False),
        journal=dict(path_sha256=digest(os.fsencode(journal)) if journal else None,
                     schema_sha256=digest(custody_journal._SCHEMA.encode()),
                     directory_mode='0700', file_mode='0600', preflight='not_run'),
        outstanding=['release_and_owner_approval','signed_peer_identities',
                     'software_local_v2_keys_and_current_record' if software else 'hardware_key_binding',
                     'durable_journal','launchd_listener_and_fd_flags'])
    return (json.dumps(report,sort_keys=True,indent=2)+'\n').encode()


def _inventory(root):
    directory = _identity(custody_journal._private(root, True))
    names = {OWNER,JOB,REPORT}
    require(set(os.listdir(root))==names)
    files = {name:_identity(custody_journal._private(root/name)) for name in names}
    require(set(os.listdir(root))==names and
            _identity(custody_journal._private(root, True))==directory)
    return directory, files


def verify(root, expected, *, staged=None):
    original = _inventory(root)
    if staged is not None:
        require(staged==original)
    inputs = _Inputs()
    receipt = (root/REPORT).read_bytes()
    require(digest(receipt)==expected)
    report = json.loads(receipt)
    require(report['sha256']=={name:_file(root/name)[0] for name in (JOB,OWNER)})
    require(snapshot(root,inputs)==receipt)
    # Last check after all blocking tools, hashes and parsing.
    require(_inventory(root)==original)
    return report


def stage(root, *, software=False, directory_first=False, development=False):
    from workbench.deployment_identity import _FIRST_DEV
    if station_deployment._RELEASE_POLICY:
        require(development==bool(_FIRST_DEV))
        if development:require(_FIRST_DEV==station_deployment._RELEASE_POLICY)
        if directory_first:
            from workbench.local_operator import first_grant
            require(all(first_grant(row[2]) for row in custody_receiver._CLIENTS.values()))
    inputs = _Inputs()
    root.mkdir(mode=0o700)
    directory = custody_journal._private(root, True)
    _, listener, _ = contract(root)
    spec = job(root,listener)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        out = Path(tmp)/'build'
        review = _BuildCopy(Path(tmp)/'source',inputs)
        options={'software':True} if software else {}
        if directory_first:options['directory_first']=True
        if development:options['development']=True
        image, frozen = builder.build(out,review=review,**options)
        require(frozen==inputs.frozen and _file(out/OWNER)[0]==image)
        os.link(out/OWNER,root/OWNER)
    require(_file(root/OWNER)[0]==image)
    _stage(root/JOB,spec)
    data = snapshot(root,inputs)
    require(('software_local_v2_keys_and_current_record' in json.loads(data)['outstanding'])==software)
    require(json.loads(data)['sha256'][OWNER]==image)
    _stage(root/REPORT,data)
    require(os.path.samestat(directory,custody_journal._private(root,True)))
    return digest(data), _inventory(root)


def main(args):
    staged = None
    if len(args)==2 and args[0] in ('build','build-software-local-test-v2','build-directory-first','build-development-first'):
        root = Path(args[1])
        require(root.is_absolute() and root.resolve()==root)
        mask = os.umask(0o077)
        try:
            expected, staged = stage(root,software=args[0]!='build',
                                     directory_first=args[0] in ('build-directory-first','build-development-first'),
                                     development=args[0]=='build-development-first')
        finally:
            os.umask(mask)
    elif len(args)==3 and args[0]=='verify':
        root, expected = Path(args[1]).absolute(), args[2]
    else:
        raise SystemExit('build|build-software-local-test-v2|build-directory-first|build-development-first FRESH_ABSOLUTE_DIR | verify DIR REVIEW_SHA256')
    report = verify(root,expected,staged=staged)
    print('integrity=ok deployment_allowed=false review_sha256',expected,
          'inputs',json.dumps(report['sealed_counts'],sort_keys=True))
    print(json.dumps(report['sha256'],sort_keys=True))
    print('custody_service_not_enrolled' if report['preview_only'] else 'independent_review_required')
    return 2 if args[0]=='verify' else 0


if __name__=='__main__':
    try:
        raise SystemExit(main(sys.argv[1:]))
    except (OSError, ValueError, TypeError, KeyError, IndexError, subprocess.SubprocessError):
        raise SystemExit('owner_stage_inconsistent') from None
