"""Offline private source overlay, never a runtime configuration loader."""
import os
from pathlib import Path
import re
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
if __name__ == '__main__':
    if not sys.flags.isolated or not sys.flags.no_site:
        raise SystemExit('use python3.12 -I -S')
    sys.path.insert(0,str(ROOT))

from workbench import local_operator as op, station_deployment as dep
from workbench.custody_issuer import _point
from workbench.software_boot import pem, digest as key_digest
from scripts.station_exchange import _object


def check(ok):
    if not ok:
        raise ValueError('operator_build_inputs')


def prepare(directory, binding):
    directory.mkdir(mode=0o700)
    key, _, grant = binding
    check(op.selected(grant))
    for name,value in [('grant',grant), ('resource.sha256',key)]:
        op._publish(directory/name,value.encode('ascii'))


def bind_pair(directory, binding, serial, *, runtime, port, home, navigation):
    """Compile only the narrow run. No operator-supplied grant, package or budget."""
    from workbench.driver_entry import (ONCE_SCOPE, ONCE_OPERATIONS, ONCE_SECONDS, ONCE_REQUESTS,
                                        FIRST_SCOPE, FIRST_OPERATIONS, FIRST_REQUESTS, PACKAGES)
    from workbench.reader_config import PACKAGE
    from workbench.driver_runtime import verify_code, verify_toolchain
    op.DeviceLease.private(directory.lstat(), directory=True)
    resource,component,grant=binding
    check(op.selected(grant) and op._private(directory/'grant',160)==grant.encode()
          and op._private(directory/'resource.sha256',64)==resource.encode()
          and dep._sha(serial.encode())==resource and component.startswith(PACKAGE+'/'))
    initial=op.first_grant(grant)
    length=0 if initial else 2
    check(type(home) is list and len(home)==length and type(navigation) is list and len(navigation)==length)
    check(all(type(s) is str and s.strip() and s.isprintable() for s in home+navigation))
    shared=dict(package=PACKAGE,data_scope='read_only',authorization_ref=grant,
                operation_scope=FIRST_SCOPE if initial else ONCE_SCOPE)
    profile=dict(shared,schema='android-ui-device/1',serial=serial,activity=component.split('/',1)[1],
                 runtime=runtime,system_port=port,home_anchor=home,navigation=[] if initial else [navigation],
                 allowed_operations=list(FIRST_OPERATIONS if initial else ONCE_OPERATIONS),helper_packages=list(PACKAGES))
    profile['profile_id']='once-'+dep._sha(dep._encode(profile))
    task=dict(shared,schema='android-ui-task/1',strategy='legacy',permissions=[],agreements=[],
              driver_profile_ref=profile['profile_id'],
              start=dict(mode='initial_observation') if initial else dict(mode='observed_home',anchor=dict(id=home[1])),
              limits=dict(max_seconds=ONCE_SECONDS,max_actions=FIRST_REQUESTS if initial else ONCE_REQUESTS))
    p,t=directory/'PROFILE',directory/'TASK'
    check(not p.exists() and not t.exists())
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        a,b=Path(tmp)/'PROFILE',Path(tmp)/'TASK'
        op._publish(a,dep._encode(profile))
        op._publish(b,dep._encode(task))
        _,intent=op.inputs(binding,a,b)
        paths={k:Path(v) for k,v in runtime.items()}
        verify_code(paths['runtime'],paths['candidate'],paths['node'])
        verify_toolchain(paths['sdk'],paths['java'])
        # Exclusive publication. Neither file alone can admit a run.
        op._publish(p,dep._encode(profile))
        op._publish(t,dep._encode(task))
        check(op.inputs(binding,p,t)[1]==intent)
    return intent


def _preparation_serial(config):
    from workbench.reader_config import load, PACKAGE
    from workbench.device_lease import DeviceLease, LeaseBlocked, operator_root
    serial=load(config,PACKAGE)[0]['serial']
    lease=DeviceLease(serial,operator_root())
    try:
        lease.inspect_prior_state()
    except LeaseBlocked as exc:
        if str(exc)!='device_quarantined':raise
        # The files are not grants. Keep the actual veto at confirmation and
        # lease acquisition, independent of offline candidate preparation.
        print('device_quarantined: offline preparation only',file=sys.stderr)
    return serial


def candidate_first(directory, binding, config, runtime_file):
    """Preselect one non-listening local port. No grant or persistent reservation."""
    import socket
    from workbench.driver_entry import read_json
    from workbench.local_first import _idle
    check(op.first_grant(binding[2]))
    serial=_preparation_serial(config)
    runtime=read_json(runtime_file,private=True)
    check(type(runtime) is dict and set(runtime)=={'runtime','candidate','node','sdk','java'}
          and all(type(v) is str and Path(v).is_absolute() for v in runtime.values()))
    # No reuse, connect, listen, forwarding query, or search for another port.
    # The real session must reacquire and check conflicts under DeviceLease.
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as held:
        held.bind(('127.0.0.1',0))
        address,port=held.getsockname()
        check(address=='127.0.0.1' and 1024<=port<=65535 and port not in (4723,5037))
        _idle(port,time.monotonic()+2)
        return bind_pair(directory,binding,serial,runtime=runtime,port=port,home=[],navigation=[])


def bind_at_console(directory, binding, config):
    serial=_preparation_serial(config)
    if not (sys.stdin.isatty() and sys.stdout.isatty() and os.tcgetpgrp(0)==os.getpgrp()):
        raise ValueError('operator_field_console_required')
    runtime={k:input(k+' absolute path: ') for k in ('runtime','candidate','node','sdk','java')}
    port=int(input('Verified exclusive system port: '))
    def selector(label):
        return [input(label+' field: '),input(label+' exact value: ')]
    initial=op.first_grant(binding[2])
    home=[] if initial else selector('Observed home anchor')
    navigation=[] if initial else selector('One verified read-only navigation')
    return bind_pair(directory,binding,serial,runtime=runtime,port=port,home=home,navigation=navigation)


def verified_exchange(directory, *, development):
    from scripts import build_exchange_object
    check(type(development) is bool)
    path = directory/'exchange.o'
    supplied = op._private(path,32*1024*1024)
    _object(path)
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)/'client'
        build_exchange_object.build(out,development=development,quiet=True)
        check((out/'exchange.o').read_bytes()==supplied)
    check(op._private(path,32*1024*1024)==supplied)
    return dep._sha(supplied)


def tables(directory, binding, reviewed, *, development=False):
    # Public inputs only. The approved digest is provided at private build
    # time. It cannot authorize execution or replace signed deployment checks.
    raw = lambda name,limit: op._private(directory/name,limit)
    resource,_,grant=binding
    check(raw('resource.sha256',64)==resource.encode() and raw('grant',160)==grant.encode())
    profile,intent=op.inputs(binding,directory/'PROFILE',directory/'TASK')
    release,station=raw('release.pem',8192),raw('issuer.pem',8192)
    for public in (release,station):
        check(re.fullmatch(b'-----BEGIN PUBLIC KEY-----\\n[A-Za-z0-9+/=\\n]+-----END PUBLIC KEY-----\\n?',public))
    _point(station)
    points=raw('local-v2.points',130)
    roots=points[:65],points[65:]
    end=time.monotonic()+5
    check(len({dep._key_identity(key,end) for key in (release,station,*map(pem,roots))})==4)
    tag=raw('station.tag',128)
    digest=verified_exchange(directory,development=development)
    policy=dep._sha(release),dep._sha(dep._encode([*dep._DOMAIN,dep._sha(station),resource,grant]))
    uid=os.getuid()
    base=op.operator_root().parent/'operator-once'
    socket,journal=str(base/'owner.sock'),str(base/'owner.db')
    check(uid==os.geteuid() and len(os.fsencode(socket))<104)
    if development:
        check(op.first_grant(grant) and tag==key_digest(b'workbench.directory-issuer/1'+_point(station)))
    domain='workbench.first-development/1' if development else 'workbench.private-operator-build/1'
    scope=dep._encode([domain,*policy,dep._sha(points),
                       dep._sha(tag),digest,uid,socket,journal,intent])
    if reviewed is None:
        return dep._sha(scope)
    check(reviewed==dep._sha(scope))
    records={
        'workbench/software_boot.py':{'_ROOTS':{policy:roots}},
        'workbench/station_deployment.py':{'_RELEASE_POLICY':frozenset([policy])},
        'workbench/custody_receiver.py':{'_CLIENTS':{policy:(uid,resource,grant,station)},
                                         '_JOURNALS':{policy:journal}},
        'workbench/custody_issuer.py':{'_OWNER':{policy:(release,tag,'run',intent,60_000_000_000)}},
        'workbench/custody_service.py':{'_LISTENERS':{policy:socket}},
        'workbench/station_exchange.py':{'_PEERS':{policy[1]:(socket,uid)}},
        'scripts/station_exchange.py':{'_OBJECTS':frozenset([(*policy,digest)])}}
    if development:
        records['workbench/deployment_identity.py']={'_FIRST_DEV':frozenset([policy])}
    return records


def overlay(out, records):
    # Only a new private build directory. Never edit public source, a live
    # station or a previously prepared overlay. Preserve all checks.
    prepared = {}
    for name,values in records.items():
        src=(ROOT/name).read_text()
        for key,value in values.items():
            initial='frozenset()' if type(value) is frozenset else '{}'
            line=key+' = '+initial
            check(src.count(line)==1)
            src=src.replace(line,key+' = '+repr(value))
        compile(src,name,'exec')
        prepared[name]=src.encode()
    out.mkdir(mode=0o700)
    for name,data in prepared.items():
        (out/name).parent.mkdir(mode=0o700,exist_ok=True)
        op._publish(out/name,data)


def main(args):
    if len(args) not in (5,7) and not (len(args)==6 and args[0]=='candidate-first'):
        raise ValueError('operator_build_arguments')
    mode,config,journal,receipt,folder=args[:5]
    initial=mode.endswith('-first')
    if initial:mode=mode.removesuffix('-first')
    development=initial and mode in ('measure-development','overlay-development')
    if development:mode=mode.removesuffix('-development')
    binding=op.source(Path(config),Path(journal),Path(receipt),initial=initial)
    folder=Path(folder)
    if mode=='prepare' and len(args)==5:
        prepare(folder,binding)
        print('private selection prepared; not approved')
    elif mode=='candidate' and initial and len(args)==6:
        candidate_first(folder,binding,Path(config),Path(args[5]))
        print('private observation candidate only; port released; not approved')
    elif mode=='bind' and len(args)==5:
        print('private candidate only; not approved:',bind_at_console(folder,binding,Path(config)))
    elif mode=='measure' and len(args)==5:
        print(tables(folder,binding,None,development=development))
    elif mode=='overlay' and len(args)==7:
        overlay(Path(args[6]),tables(folder,binding,args[5],development=development))
        print('private source overlay only; no enrollment or activation')
    else:
        raise ValueError('operator_build_arguments')


if __name__=='__main__':
    try:
        main(sys.argv[1:])
    except FileNotFoundError as exc:
        name=Path(exc.filename).name
        print('operator_missing_'+name if name in ('PROFILE','TASK','issuer.pem','release.pem',
            'station.tag','exchange.o','local-v2.points') else 'operator_missing_input',file=sys.stderr)
        sys.exit(2)
    except ValueError as exc:
        print(str(exc) if str(exc) in ('device_quarantined','device_busy','lease_state_missing',
                                      'operator_field_console_required','local_listener_busy_or_unknown')
              else 'operator_build_unverified',file=sys.stderr)
        sys.exit(2)
    except Exception:
        print('operator_build_unverified',file=sys.stderr)
        sys.exit(2)
