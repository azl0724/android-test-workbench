"""Offline private source overlay, never a runtime configuration loader."""
import os
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if __name__ == '__main__':
    if not sys.flags.isolated or not sys.flags.no_site:
        raise SystemExit('use python3.12 -I -S')
    sys.path.insert(0,str(ROOT))

from workbench import local_operator as op, station_deployment as dep
from workbench.custody_issuer import _point
from workbench.software_boot import pem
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


def tables(directory, binding, reviewed):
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
    digest=dep._sha(raw('exchange.o',32*1024*1024))
    _object(directory/'exchange.o')
    check(dep._sha(raw('exchange.o',32*1024*1024))==digest)
    policy=dep._sha(release),dep._sha(dep._encode([*dep._DOMAIN,dep._sha(station),resource,grant]))
    uid=os.getuid()
    base=op.operator_root().parent/'operator-once'
    socket,journal=str(base/'owner.sock'),str(base/'owner.db')
    check(uid==os.geteuid() and len(os.fsencode(socket))<104)
    scope=dep._encode(['workbench.private-operator-build/1',*policy,dep._sha(points),
                       dep._sha(tag),digest,uid,socket,journal,intent])
    if reviewed is None:
        return dep._sha(scope)
    check(reviewed==dep._sha(scope))
    return {
        'workbench/software_boot.py':{'_ROOTS':{policy:roots}},
        'workbench/station_deployment.py':{'_RELEASE_POLICY':frozenset([policy])},
        'workbench/custody_receiver.py':{'_CLIENTS':{policy:(uid,resource,grant,station)},
                                         '_JOURNALS':{policy:journal}},
        'workbench/custody_issuer.py':{'_OWNER':{policy:(release,tag,'run',intent,60_000_000_000)}},
        'workbench/custody_service.py':{'_LISTENERS':{policy:socket}},
        'workbench/station_exchange.py':{'_PEERS':{policy[1]:(socket,uid)}},
        'scripts/station_exchange.py':{'_OBJECTS':frozenset([(*policy,digest)])}}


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
    if len(args) not in (5,7):
        raise ValueError('operator_build_arguments')
    mode,config,journal,receipt,folder=args[:5]
    binding=op.source(Path(config),Path(journal),Path(receipt))
    folder=Path(folder)
    if mode=='prepare' and len(args)==5:
        prepare(folder,binding)
        print('private selection prepared; not approved')
    elif mode=='measure' and len(args)==5:
        print(tables(folder,binding,None))
    elif mode=='overlay' and len(args)==7:
        overlay(Path(args[6]),tables(folder,binding,args[5]))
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
    except Exception:
        print('operator_build_unverified',file=sys.stderr)
        sys.exit(2)
