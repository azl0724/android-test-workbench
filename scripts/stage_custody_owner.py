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

if __name__ == '__main__':
    if not (sys.flags.isolated and sys.flags.no_site):
        raise SystemExit('use python3.12 -I -S')
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import build_custody_service as builder
from scripts.build_station_host import _file, _stage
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


def contract(root):
    # Only use existing sealed tables. No environment, path override, config
    # file or argument can populate them. Presence is NOT approval.
    policy = station_deployment._RELEASE_POLICY
    tables = dict(clients=custody_receiver._CLIENTS, owners=custody_issuer._OWNER,
                  listeners=custody_service._LISTENERS, journals=custody_receiver._JOURNALS)
    peers = station_exchange._PEERS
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
            all(re.fullmatch('[0-9a-f]{64}',part) for part in key) and set(peers)=={key[1]})
    path, uid, cdhash = peers[key[1]]
    require(path==listener and type(uid) is int and uid==os.geteuid()
            and tables['clients'][key][0]==uid and re.fullmatch('[0-9a-f]{40}',cdhash))
    for name in (listener, journal):
        require(type(name) is str and name.startswith('/') and not name.startswith('//')
                and '\x00' not in name and os.path.normpath(name)==name
                and Path(name).name and not Path(name).is_relative_to(root))
    require(listener!=journal and not journal.startswith(listener+'/')
            and not listener.startswith(journal+'/'))
    return counts, listener, journal


def job(root, listener):
    require(len(os.fsencode(listener)) < 104)
    image = str(root/OWNER)
    return plistlib.dumps(dict(Label='org.workbench.custody.owner', Disabled=True,
        Program=image, ProgramArguments=[image], KeepAlive=False, RunAtLoad=False,
        Sockets=dict(WorkbenchCustody=dict(SockType='stream', SockPassive=True,
                                          SockPathName=listener, SockPathMode=0o600))))


def sources():
    return {name:_file(builder.ROOT/'workbench'/(name+'.py'))[0] for name in builder.MODULES}


def build_inputs():
    paths = [builder.MAC/name for name in ('custody_service.h','custody_service.c',
             'custody_owner.m','custody_receiver.c','custody_peer.h','custody_budget.h')]
    paths += [Path(builder.__file__), Path(__file__), builder.ROOT/'workbench/station_exchange.py']
    return {p.name:_file(p)[0] for p in paths}


def snapshot(root, frozen, inputs):
    custody_journal._private(root, True)
    counts, listener, journal = contract(root)
    require(inputs==build_inputs() and frozen==sources())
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
    for symbol in (b'_WBRunProductOwner',b'_WBRegisterCustodyService',b'_launch_activate_socket'):
        require(names.count(symbol)==1)
    require(files=={name:_file(root/name) for name in files}
            and inputs==build_inputs() and frozen==sources())
    report = dict(schema='workbench.owner-stage/1', deployment_allowed=False,
        sha256={name:f[0] for name,f in files.items()}, frozen=frozen,
        build_inputs=inputs, owner_seconds=station_deployment.OWNER_SECONDS,
        sealed_counts=counts, preview_only=journal is None,
        socket=dict(name='WorkbenchCustody', family='AF_UNIX', descriptors=1,
                    nonblocking_required=True, runtime_verified=False),
        journal=dict(path_sha256=digest(os.fsencode(journal)) if journal else None,
                     schema_sha256=digest(custody_journal._SCHEMA.encode()),
                     directory_mode='0700', file_mode='0600', preflight='not_run'),
        outstanding=['release_and_owner_approval','signed_peer_identities','hardware_key_binding',
                     'durable_journal','launchd_listener_and_fd_flags'])
    return (json.dumps(report,sort_keys=True,indent=2)+'\n').encode()


def verify(root, expected):
    custody_journal._private(root, True)
    require({p.name for p in root.iterdir()}=={OWNER,JOB,REPORT})
    custody_journal._private(root/REPORT)
    original = _file(root/REPORT)
    require(original[0]==expected)
    receipt = (root/REPORT).read_bytes()
    require(digest(receipt)==expected)
    measured = {name:_file(root/name) for name in (JOB,OWNER)}
    require(json.loads(receipt)['sha256']=={name:f[0] for name,f in measured.items()})
    data = snapshot(root,sources(),build_inputs())
    require(data==receipt and _file(root/REPORT)==original and
            all(_file(root/name)==f for name,f in measured.items()))
    return json.loads(data)


def stage(root):
    inputs = build_inputs()
    root.mkdir(mode=0o700)
    custody_journal._private(root, True)
    _, listener, _ = contract(root)
    spec = job(root,listener)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        out = Path(tmp)/'build'
        image, frozen = builder.build(out,review_only=True)
        require(_file(out/OWNER)[0]==image)
        os.link(out/OWNER,root/OWNER)
    require(_file(root/OWNER)[0]==image)
    _stage(root/JOB,spec)
    data = snapshot(root,frozen,inputs)
    require(json.loads(data)['sha256'][OWNER]==image)
    _stage(root/REPORT,data)
    return digest(data)


def main(args):
    if len(args)==2 and args[0]=='build':
        root = Path(args[1])
        require(root.is_absolute() and root.resolve()==root)
        mask = os.umask(0o077)
        try:
            expected = stage(root)
        finally:
            os.umask(mask)
    elif len(args)==3 and args[0]=='verify':
        root, expected = Path(args[1]).absolute(), args[2]
    else:
        raise SystemExit('build FRESH_ABSOLUTE_DIR | verify DIR REVIEW_SHA256')
    report = verify(root,expected)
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
