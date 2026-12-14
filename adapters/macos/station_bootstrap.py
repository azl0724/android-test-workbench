"""Compiled into the Mac launcher; no site, user import path or script argument."""
import hashlib
import os
from pathlib import Path
import stat
import sys


def verify():
    root = Path(sys.executable).parent / 'payload'
    flags = sys.flags
    if not (flags.isolated and flags.no_site and flags.safe_path and flags.dont_write_bytecode):
        raise ValueError
    for directory in (root, root/'scripts', root/'workbench'):
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o022:
            raise ValueError
        expected = {p.name for p in map(Path, PAYLOAD) if p.parent == directory.relative_to(root)}
        if directory == root:
            expected.update(('scripts', 'workbench'))
        if {p.name for p in directory.iterdir()} != expected:
            raise ValueError
    for rel, digest in PAYLOAD.items():
        path = root / rel
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o022
                or hashlib.sha256(path.read_bytes()).hexdigest() != digest):
            raise ValueError
    sys.path.append(str(root))
    from workbench import _mac_attended
    from workbench.mac_guest_preflight import _mapped_image
    from workbench import station_worker
    station_worker.worker_sha = WORKER_SHA
    import time
    if (_mac_attended.__spec__.origin != 'built-in'
            or _mapped_image(os.getpid(), os.stat(sys.executable), time.monotonic()+3) != os.getpid()
            or station_worker.interpreter() != WORKER):
        raise ValueError


def stop(reason):
    print(reason, file=sys.stderr)
    raise SystemExit(2)


try:
    verify()
except Exception:
    stop('station_host_integrity')

from workbench.cli import main, parser

if HELPER_PIN is not None and sys.argv[1:] != ['--check-build']:
    import json
    from workbench.helper_install_read import run
    if sys.argv[1:] not in (['--check-helper-read'], ['--attended-helper-installation']):
        stop('helper_read_scope')
    check = sys.argv[1] == '--check-helper-read'
    try:
        receipt = run(HELPER_PIN, check_only=check)
    except (Exception, KeyboardInterrupt):
        stop('helper_read_unconfirmed:quarantine_retained')
    print(json.dumps(receipt, sort_keys=True))
    # An observation never grants recovery or installation.
    sys.exit(0 if check else 2)

if sys.argv[1:] == ['--check-first-site']:
    from workbench.first_site import enabled, prepare_site
    from workbench.local_operator import inputs, source
    root=Path(sys.executable).parent/'first-session'
    if not enabled():stop('first_site_mode_required')
    if not root.is_dir():stop('first_site_registration_missing')
    try:
        original=source(root/'CONFIG',root/'JOURNAL',root/'RECEIPT',initial=True)
        profile,_=inputs(original,root/'PROFILE',root/'TASK')
        prepare_site(profile)
    except Exception:
        stop('first_site_input_unverified')
    print('first-site public binding checked; no issuance, lease, session or device')
elif sys.argv[1:] == ['--check-build']:
    import subprocess
    from workbench.station_deployment import _builtin, _RELEASE_NAME, _NAME
    if not callable(_builtin(_RELEASE_NAME).approval):
        stop('station_release_reader_identity')
    station=_builtin(_NAME)
    if not all(callable(getattr(station,n,None)) for n in
               ('enrollment','authorize','activate','revoke_reservation','custodian_linked')):
        stop('station_builtin_identity')
    if station.check_opener() is not True:
        stop('station_opener_identity')
    print('product opener constructed; no custody invocation')
    check = subprocess.run([WORKER, '-I', '-S', '-B', '-c',
        'import sys;sys.exit(int(any(x in sys.builtin_module_names for x in '
        '("_workbench_station_v1","_workbench_release_v1","workbench._mac_attended"))))'],
        cwd='/', env={}, timeout=5, stdin=subprocess.DEVNULL)
    if check.returncode:
        stop('station_worker_identity')
    builder = Path(sys.executable).parent/'payload/scripts/prepare_policy_driver.py'
    probe = subprocess.run([WORKER, '-I', '-S', '-B', str(builder), '--help'],
                           cwd='/', env={}, timeout=5, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE)
    if probe.returncode or b'--route-a-candidate' not in probe.stdout:
        stop('station_builder_identity')
    print('isolated host; attended, release and station built-in; separate worker; no activation')
elif ((len(sys.argv)==5 and sys.argv[1] in ('--prepare-local-once','--prepare-local-first')) or
      (len(sys.argv)==7 and sys.argv[1] in ('--approve-local-once','--approve-local-first'))):
    from workbench.local_operator import source, approve
    try:
        binding=source(*map(Path,sys.argv[2:5]),initial=sys.argv[1].endswith('-first'))
        if len(sys.argv)==5:
            print('candidate only; no approval or device access')
            print('resource.sha256',binding[0])
            print('grant',binding[2])
        else:
            print('operator current record',approve(binding,*map(Path,sys.argv[5:])))
    except Exception as exc:
        stop(str(exc) if str(exc) in ('operator_release_policy_missing','device_quarantined',
                                     'device_busy','driver_station_enrollment_unverified')
             else 'operator_input_or_confirmation_unverified')
elif sys.argv[1:]==['--check-deployment']:
    import json
    from workbench.station_deployment import deployment_preflight
    result=deployment_preflight()
    print(json.dumps(result,sort_keys=True))
    sys.exit(0 if result['status']=='enrollment_verified' else 2)
elif (len(sys.argv)==5 and sys.argv[1:3]==['inspect-quarantine','--guest-read-config']
      and sys.argv[4]=='--attended-launcher-component'):
    # Only this fixed, journalled recovery read. main verifies independent
    # enrollment before opening the original recovery lock.
    sys.exit(main())
elif sys.argv[1:2] in (['run'], ['retest']):
    args = parser().parse_args()
    if (sys.argv[1:6]==['run','--package','com.pengyou.cloneapp',
                         '--guest-read-preflight','--guest-read-config']
            and len(sys.argv) in (9,10) and sys.argv[7]=='--output'
            and sys.argv[9:] in ([], ['--guest-qtscrcpy-peer'])):
        sys.exit(main())
    if (not args.device_profile or not args.task_config or args.serial is not None
            or args.guest_read_config or args.guest_qtscrcpy_peer or args.guest_read_preflight
            or args.driver_route != 'B'):
        stop('station_requires_protected_task')
    sys.exit(main())
else:
    stop('station_command_scope')
