"""Create one original-operator directory enrollment. Never grants a run."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':
    if not (sys.flags.isolated and sys.flags.no_site and sys.platform=='darwin'):
        raise SystemExit('requires isolated macOS Python -I -S')
    sys.path.insert(0,str(ROOT))

from scripts import build_exchange_object, stage_operator_build as stage
from workbench import local_operator as op, software_boot as sw, station_deployment as dep
from workbench.device_lease import DeviceLease


def public_inputs(points):
    if set(points)!={'release','issuer','current','approval'}:
        raise ValueError('local_first_roles')
    keys={name:sw.pem(point) for name,point in points.items()}
    end=time.monotonic()+10
    prints={name:dep._key_identity(key,end) for name,key in keys.items()}
    if len(set(prints.values()))!=4:
        raise ValueError('local_first_duplicate')
    return {'release.pem':keys['release'],'issuer.pem':keys['issuer'],
            'local-v2.points':points['current']+points['approval'],
            'station.tag':sw.digest(b'workbench.directory-issuer/1'+points['issuer'])},prints


def material(root,binding):
    dest=root/'inputs'
    for directory in (root,dest,root/'points'):
        DeviceLease.private(directory.lstat(),directory=True)
    inputs,prints=public_inputs({k:op._private(root/'points'/(k+'.pub'),65)
                                for k in ('release','issuer','current','approval')})
    inputs.update({'resource.sha256':binding[0].encode(),'grant':binding[2].encode()})
    for name,data in inputs.items():
        if op._private(dest/name,len(data))!=data:raise ValueError('local_first_input_changed')
    endpoint=op._private(dest/'exchange.o',32*1024*1024)
    receipt=dict(schema='workbench.local-first-material/1',uid=os.getuid(),
                 approved=False,spki_sha256=prints,
                 files={k:dep._sha(v) for k,v in (inputs|{'exchange.o':endpoint}).items()})
    return dep._encode(receipt),inputs,endpoint


def link_only(original,root,out,*,development=False):
    # Build pins only. Intentionally no peer, station client, run intent,
    # signed release, deployment identity or decision. Never run this image.
    if not root.is_absolute() or root.resolve()!=root or not os.getuid() or os.getuid()!=os.geteuid():
        raise ValueError('local_first_directory')
    binding=op.source(*original,initial=True)
    if not op.first_grant(binding[2]):raise ValueError('local_first_scope')
    record,items,obj=material(root,binding)
    if op._private(root/'material.json',8192)!=record:raise ValueError('local_first_changed')
    with tempfile.TemporaryDirectory(dir=root) as d:
        build_exchange_object.build(Path(d)/'check')
        if (Path(d)/'check/exchange.o').read_bytes()!=obj:raise ValueError('local_first_object')
        if development:
            # Never mutate the original registration or its Apple-mode pin.
            build_exchange_object.build(Path(d)/'development',development=True)
            obj=(Path(d)/'development/exchange.o').read_bytes()
            dest=root/'development-inputs'
            dest.mkdir(mode=0o700)
            for name,data in items.items():op._publish(dest/name,data)
            op._publish(dest/'exchange.o',obj)
    policy=(dep._sha(items['release.pem']),dep._sha(dep._encode(
        [*dep._DOMAIN,dep._sha(items['issuer.pem']),binding[0],binding[2]])))
    points=items['local-v2.points']
    if (material(root,op.source(*original,initial=True))[0]!=record
            or op._private(root/'material.json',8192)!=record):
        raise ValueError('local_first_changed')
    records={
        'workbench/software_boot.py':{'_ROOTS':{policy:(points[:65],points[65:])}},
        'workbench/station_deployment.py':{'_RELEASE_POLICY':frozenset([policy])},
        'scripts/station_exchange.py':{'_OBJECTS':frozenset([(*policy,dep._sha(obj))])}}
    if development:
        records['workbench/deployment_identity.py']={'_FIRST_DEV':frozenset([policy])}
    stage.overlay(out,records)


def observer_request(original,root):
    # The one preimage consumed by scripts.observer_issuer.approved_spki.
    # No arbitrary message input, signing, or publication to a live station.
    if not root.is_absolute() or root.resolve()!=root:raise ValueError('local_first_directory')
    binding=op.source(*original,initial=True)
    record,items,_=material(root,binding)
    if not op.first_grant(binding[2]) or record!=op._private(root/'material.json',8192):
        raise ValueError('local_first_changed')
    fields=[dep._sha(items['issuer.pem']),binding[0],binding[2]]
    policy=[dep._sha(items['release.pem']),dep._sha(dep._encode([*dep._DOMAIN,*fields]))]
    if binding!=op.source(*original,initial=True):raise ValueError('local_first_changed')
    op._publish(root/'observer-scope.request',dep._encode(['workbench.observer-build/1',*policy,*fields]))


def bootstrap(original,root):
    if not root.is_absolute() or root.resolve()!=root or os.getuid()!=os.geteuid() or not os.getuid():
        raise ValueError('local_first_directory')
    DeviceLease.private(root.parent.lstat(),directory=True)
    binding=op.source(*original,initial=True)
    if not op.first_grant(binding[2]):raise ValueError('local_first_scope')
    root.mkdir(mode=0o700)
    dest=root/'inputs'
    stage.prepare(dest,binding)
    with tempfile.TemporaryDirectory(dir=root) as d:
        binary=Path(d)/'bootstrap'
        env={'PATH':'/usr/bin:/bin','LC_ALL':'C'}
        subprocess.run(['/usr/bin/xcrun','clang','-arch','arm64','-Wall','-Werror','-fobjc-arc',
                        ROOT/'adapters/macos/bootstrap_local_first.m','-framework','Security',
                        '-framework','Foundation','-o',binary],env=env,check=True,timeout=30)
        build_exchange_object.build(Path(d)/'exchange')
        obj=Path(d)/'exchange/exchange.o'
        stage._object(obj)
        op._publish(dest/'exchange.o',obj.read_bytes())
        subprocess.run([binary],cwd=root,env=env,check=True,timeout=15)
    inputs,_=public_inputs({k:op._private(root/'points'/(k+'.pub'),65)
                                for k in ('release','issuer','current','approval')})
    for name,data in inputs.items():op._publish(dest/name,data)
    if op.source(*original,initial=True)!=binding:raise ValueError('local_first_changed')
    op._publish(root/'material.json',material(root,binding)[0])


if __name__=='__main__':
    os.umask(0o077)
    try:
        if len(sys.argv)==6 and sys.argv[1]=='observer-request':
            observer_request(tuple(map(Path,sys.argv[2:5])),Path(sys.argv[5]))
            print('observer scope prepared; not signed')
        elif len(sys.argv)==7 and sys.argv[1] in ('link-only','link-development-first'):
            link_only(tuple(map(Path,sys.argv[2:5])),Path(sys.argv[5]),Path(sys.argv[6]),
                      development=sys.argv[1]=='link-development-first')
            print('build pins only; no peer or run authority')
        elif len(sys.argv)==5 and not sys.argv[1].startswith('-') and sys.argv[1] not in ('link-only','link-development-first','observer-request'):
            bootstrap(tuple(map(Path,sys.argv[1:4])),Path(sys.argv[4]))
            print('four persistent software roles; private inputs staged; no approval or deployment')
        else:
            raise SystemExit('[observer-request|link-only|link-development-first] CONFIG JOURNAL COMPONENT SITE [FRESH_OVERLAY]')
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        print('local_first_incomplete',type(exc).__name__,file=sys.stderr)
        sys.exit(2)
