"""Build an isolated Darwin host. Private links never execute the result."""
import hashlib
import os
import json
from pathlib import Path
import platform
import stat
import subprocess
import sys
import sysconfig
import tempfile


ROOT = Path(__file__).resolve().parents[1]
MAC = ROOT/'adapters/macos'
MODULES = """
business_html.py page_evidence.py page_png.py retry_contract.py
__init__.py __main__.py _darwin_image_worker.py android.py appium_build_reader.mjs
appium_build_reader.py attended_identity.py build_attended.py cli.py compare.py
component_commit.py component_journal.py custody_server.py carrier.py deployment_identity.py owner_activation.py device_lease.py driver_entry.py
driver_errors.py driver_runtime.py driver_runtime_pin.json driver_session.py
driver_toolchain_pin.json explore.py guest_baseline.py helper_admission.py
helper_terminal.py identity_observation.py lease_recovery.py lifecycle_evidence.py
first_site.py local_first.py local_operator.py local_run_provider.py mac_bootstrap.py mac_guest_preflight.py observed_html.py observed_trace.py owned_adb.py
owned_appium_child.mjs owned_appium_child.py peer_bridge.py peer_observation.py
probes.py qt_adb_release.py reader_config.py reader_scratch.py recovery_helpers.py
recovery_identity.py recovery_listener.py report.py resource_nomination.py
reader_registration.py resource_receipt.py retained_identity.py router_witness.py rules.py
run_helper_builds.py run_provider_channel.py run_resource.py run_selection_watch.py
sealed_listener.py software_boot.py station_deployment.py station_exchange.py station_receipt.py station_runtime.py station_worker.py transport_selection.py
ui_android.py ui_elements.py ui_http.py ui_http_evidence.py ui_observation.py
ui_profile.py ui_scroll.py ui_viewport.py
""".split()


def _stamp(path):
    return _identity(path.lstat())


def _identity(st):
    return (st.st_dev, st.st_ino, st.st_mode, st.st_nlink, st.st_size, st.st_ctime_ns)


def _stage(path,data):
    with path.open('xb') as stream:
        stream.write(data)
        stream.flush()
        return hashlib.sha256(data).hexdigest(),_identity(os.fstat(stream.fileno()))


def _file(path, worker=False):
    before = _stamp(path)
    if not stat.S_ISREG(before[2]) or (not worker and (before[3] != 1 or before[2] & 0o022)):
        raise ValueError('station_review_file')
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if _stamp(path) != before:
        raise ValueError('station_review_changed')
    return digest, before


def _index(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode('ascii')).hexdigest()


def snapshot(image):
    """Private comparison across build and preflight; never export file identities."""
    payload = image.parent/'payload'
    entries, stamps = {}, {}
    for directory in (payload, payload/'scripts', payload/'workbench'):
        key = directory.relative_to(payload).as_posix()
        before = _stamp(directory)
        if not stat.S_ISDIR(before[2]) or before[2] & 0o022:
            raise ValueError('station_review_directory')
        stamps[key] = before
        for path in directory.iterdir():
            if path in (payload/'scripts', payload/'workbench'):
                continue
            name = path.relative_to(payload).as_posix()
            entries[name], stamps[name] = _file(path)
        if _stamp(directory) != before:
            raise ValueError('station_review_changed')
    host, stamps[':host'] = _file(image)
    worker, stamps[':worker'] = _file(Path(sys.executable).resolve(strict=True), worker=True)
    return dict(host=host, worker=worker, payload=_index(entries), generation=_index(stamps))


def _checked_seal(image, original):
    if original is not None:
        if stat.S_IMODE(original[1][2])!=0o600 or _file(image)!=original:
            raise ValueError('station_review_changed')
    seal = snapshot(image)
    if original is not None and (seal['host']!=original[0] or _file(image)!=original):
        raise ValueError('station_review_changed')
    return seal


def build(out, *, exchange_inputs=None, first=False, helper_pin=None):
    if helper_pin is not None and not first:
        raise ValueError('incompatible_host_modes')
    if first and exchange_inputs is not None:
        raise ValueError('incompatible_host_modes')
    if (sys.platform != 'darwin' or platform.machine() != 'arm64'
            or sys.implementation.name != 'cpython' or sys.version_info[:2] != (3, 12)
            or not sys.flags.isolated or not sys.flags.no_site):
        raise SystemExit('use macOS arm64 python3.12 -I -S scripts/build_station_host.py DEST')
    if exchange_inputs is not None:
        # Isolated python -I -S: import only from this reviewed checkout.
        sys.path.insert(0,str(ROOT))
        try:
            from scripts.station_exchange import prepare
            link = prepare(exchange_inputs)
        finally:
            sys.path.pop(0)
    out.mkdir(mode=0o700)
    out = out.resolve(strict=True)
    image = out/'workbench-host'
    payload = out/'payload'
    payload.mkdir(mode=0o700)
    inputs = {}
    modules = MODULES + (['helper_install_read.py'] if helper_pin is not None else [])
    for package, names in [('', ('smoke_settings.py',)), ('workbench', modules),
                              ('scripts', ('prepare_policy_driver.py', 'policy_caps.mjs',
                                           'owned_peer_session.mjs', 'owned_peer_wire.mjs',
                                           'owned_appium_routes.mjs'))]:
        if package:
            (payload/package).mkdir(mode=0o700)
        for name in names:
            src = ROOT/package/name
            if src.is_symlink() or not src.is_file():
                raise ValueError('station_build_input')
            rel = src.relative_to(ROOT).as_posix()
            data = src.read_bytes()
            (payload/rel).write_bytes(data)
            inputs[rel] = hashlib.sha256(data).hexdigest()
    worker = Path(sys.executable).resolve(strict=True)
    worker_sha = _file(worker, worker=True)[0]
    original = _compile(image,payload,inputs,worker,worker_sha,None if exchange_inputs is None else link,
                        **({'first':True} if first else {}),
                        **({'helper_pin':helper_pin} if helper_pin is not None else {}))
    if exchange_inputs is not None and original is None:
        raise ValueError('station_review_changed')
    seal = _checked_seal(image,original)
    if seal['worker'] != worker_sha or seal['payload'] != _index(inputs):
        raise ValueError('station_review_inputs')
    if exchange_inputs is None:
        subprocess.run([str(image),'--check-build'],cwd='/',env={},check=True,timeout=10)
    if _checked_seal(image,original) != seal:
        raise ValueError('station_review_changed')
    print('unenrolled launcher sha256' if exchange_inputs is None else
          'private link only; unapproved, not executed; sha256', seal['host'])
    print('station-build-seal', json.dumps(seal, sort_keys=True))


def _compile(image, payload, inputs, worker, worker_sha, link, *, first=False, helper_pin=None):
    prefix = Path(sys.base_prefix).resolve(strict=True)
    stdlib = prefix/'lib/python3.12'
    entry = (f'PAYLOAD = {inputs!r}\nWORKER = {str(worker)!r}\n'
             f'WORKER_SHA = {worker_sha!r}\nHELPER_PIN = {helper_pin!r}\n'
             + (MAC/'station_bootstrap.py').read_text(encoding='utf-8'))
    with tempfile.TemporaryDirectory() as tmp:
        extra,staged = ([],None) if link is None else link.stage(Path(tmp))
        header = Path(tmp)/'station_inputs.h'
        header_stamp = _stage(header,'\n'.join([
            '#define WB_STDLIB L'+json.dumps(str(stdlib)),
            '#define WB_DYNLOAD L'+json.dumps(str(stdlib/'lib-dynload')),
            '#define WB_PREFIX '+json.dumps(str(prefix)),
            '#define WB_WORKER '+json.dumps(str(worker)),
            '#define WB_ENTRY '+json.dumps(entry), '']).encode('ascii'))
        if _file(header)!=header_stamp:
            raise ValueError('station_build_input')
        if link is not None:
            link.check_inputs(Path(tmp),staged)
        subprocess.run(['/usr/bin/xcrun', 'clang', '-arch', 'arm64', '-fobjc-arc',
                        *(['-DWB_FIRST_SESSION'] if first else []),
                        '-I'+sysconfig.get_path('include'), '-I'+tmp,
                        str(MAC/'station_main.c'), str(MAC/'station_release.c'), str(MAC/'station_runtime.c'),
                        '-DWB_MANAGED_CUSTODIAN', '-DWB_SERVER_DECISIONS', str(MAC/'station_opener.c'),
                        str(MAC/'station_custody.c'), str(MAC/'station_provider.c'), *extra,
                        str(MAC/'mac_attended.m'), str(prefix/'Python'),
                        '-framework','Foundation','-framework','LocalAuthentication',
                        '-framework','SystemConfiguration','-framework','ApplicationServices',
                        '-framework','Security','-o',str(image if link is None
                                                          else Path(tmp)/'linked')], check=True, timeout=90,
                       env={'PATH':'/usr/bin:/bin','LC_ALL':'C'})
        if _file(header)!=header_stamp:
            raise ValueError('station_review_changed')
        if link is not None:
            linked = Path(tmp)/'linked'
            verified = _file(linked)
            link.check(Path(tmp),linked,payload,staged)
            data = linked.read_bytes()
            if _file(linked)!=verified or hashlib.sha256(data).hexdigest()!=verified[0]:
                raise ValueError('station_review_changed')
            with image.open('xb') as dest:
                os.fchmod(dest.fileno(),0o600)
                dest.write(data)
                dest.flush()
                original = verified[0],_identity(os.fstat(dest.fileno()))
            link.check_inputs(Path(tmp),staged)
            if _file(image)!=original:
                raise ValueError('station_review_changed')
            return original


def helper_reader(source, pin, out):
    """Separate read-only image. The digest comes from a prior private review."""
    import time
    if not sys.flags.isolated or not sys.flags.no_site:
        raise SystemExit('use python3.12 -I -S')
    sys.path.insert(0, str(ROOT))
    from scripts.prepare_first_site import review
    from workbench import helper_install_read as reader, local_operator as op
    root = source/'first-session'
    if hashlib.sha256(review(source/'workbench-host', root)).hexdigest() != pin:
        raise ValueError('helper_review_mismatch')
    _, _, current = reader.inputs(root, pin, time.monotonic()+10)
    snapshot = {name: op._private(root/name, 65536) for name in reader._FILES}
    current()
    build(out, first=True, helper_pin=pin)
    target = out/'helper-inputs'
    target.mkdir(mode=0o700)
    for name, raw in snapshot.items():
        op._publish(target/name, raw)
    reader.inputs(target, pin, time.monotonic()+10)


if __name__ == '__main__':
    if len(sys.argv)==2 and sys.argv[1] and not sys.argv[1].startswith('-'):
        build(Path(sys.argv[1]))
    elif len(sys.argv)==3 and sys.argv[1]=='--first-observation':
        build(Path(sys.argv[2]),first=True)
    elif len(sys.argv)==5 and sys.argv[1]=='--helper-review':
        helper_reader(Path(sys.argv[2]),sys.argv[3],Path(sys.argv[4]))
    elif (len(sys.argv)==4 and sys.argv[1]=='--link-exchange'
          and all(arg and not arg.startswith('-') for arg in sys.argv[2:])):
        try:
            build(Path(sys.argv[3]),exchange_inputs=Path(sys.argv[2]))
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            reason = str(error)
            print(reason if reason in ('station_exchange_release_policy_missing',
                                       'station_exchange_object_pin_missing') else
                  'station_exchange_build_unconfirmed', file=sys.stderr)
            raise SystemExit(2) from None
    else:
        raise SystemExit('expected [--link-exchange INPUTS] DEST')
