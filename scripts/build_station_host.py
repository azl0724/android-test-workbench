"""Build the unenrolled host in a new, private output directory on Darwin."""
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys
import sysconfig
import tempfile


ROOT = Path(__file__).resolve().parents[1]
MAC = ROOT/'adapters/macos'
MODULES = """
__init__.py __main__.py _darwin_image_worker.py android.py appium_build_reader.mjs
appium_build_reader.py attended_identity.py build_attended.py cli.py compare.py
component_commit.py component_journal.py device_lease.py driver_entry.py
driver_errors.py driver_runtime.py driver_runtime_pin.json driver_session.py
driver_toolchain_pin.json explore.py guest_baseline.py helper_admission.py
helper_terminal.py identity_observation.py lease_recovery.py lifecycle_evidence.py
local_run_provider.py mac_guest_preflight.py observed_html.py observed_trace.py owned_adb.py
owned_appium_child.mjs owned_appium_child.py peer_bridge.py peer_observation.py
probes.py qt_adb_release.py reader_config.py reader_scratch.py recovery_helpers.py
recovery_identity.py recovery_listener.py report.py resource_nomination.py
resource_receipt.py retained_identity.py router_witness.py rules.py
run_helper_builds.py run_provider_channel.py run_resource.py run_selection_watch.py
sealed_listener.py station_deployment.py station_runtime.py station_worker.py transport_selection.py
ui_android.py ui_elements.py ui_http.py ui_http_evidence.py ui_observation.py
ui_profile.py ui_scroll.py ui_viewport.py
""".split()


def build(out):
    if (sys.platform != 'darwin' or platform.machine() != 'arm64'
            or sys.implementation.name != 'cpython' or sys.version_info[:2] != (3, 12)
            or not sys.flags.isolated or not sys.flags.no_site):
        raise SystemExit('use macOS arm64 python3.12 -I -S scripts/build_station_host.py DEST')
    out.mkdir(mode=0o700)
    out = out.resolve(strict=True)
    image = out/'workbench-host'
    payload = out/'payload'
    payload.mkdir(mode=0o700)
    inputs = {}
    for package, names in [('', ('smoke_settings.py',)), ('workbench', MODULES),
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
    prefix = Path(sys.base_prefix).resolve(strict=True)
    worker = Path(sys.executable).resolve(strict=True)
    stdlib = prefix/'lib/python3.12'
    entry = (f'PAYLOAD = {inputs!r}\nWORKER = {str(worker)!r}\n'
             f'WORKER_SHA = {hashlib.sha256(worker.read_bytes()).hexdigest()!r}\n'
             + (MAC/'station_bootstrap.py').read_text(encoding='utf-8'))
    with tempfile.TemporaryDirectory() as tmp:
        header = Path(tmp)/'station_inputs.h'
        header.write_text('\n'.join([
            '#define WB_STDLIB L'+json.dumps(str(stdlib)),
            '#define WB_DYNLOAD L'+json.dumps(str(stdlib/'lib-dynload')),
            '#define WB_PREFIX '+json.dumps(str(prefix)),
            '#define WB_WORKER '+json.dumps(str(worker)),
            '#define WB_ENTRY '+json.dumps(entry), '']), encoding='ascii')
        subprocess.run(['/usr/bin/xcrun', 'clang', '-arch', 'arm64', '-fobjc-arc',
                        '-I'+sysconfig.get_path('include'), '-I'+tmp,
                        str(MAC/'station_main.c'), str(MAC/'station_release.c'), str(MAC/'station_runtime.c'),
                        str(MAC/'station_opener.c'), str(MAC/'station_custody.c'),
                        str(MAC/'mac_attended.m'), str(prefix/'Python'),
                        '-framework','Foundation','-framework','LocalAuthentication',
                        '-framework','SystemConfiguration','-framework','ApplicationServices',
                        '-framework','Security','-o',str(image)], check=True, timeout=90)
    subprocess.run([str(image),'--check-build'],cwd='/',env={},check=True,timeout=10)
    print('unenrolled launcher sha256',hashlib.sha256(image.read_bytes()).hexdigest())


if __name__ == '__main__':
    if len(sys.argv)!=2:
        raise SystemExit('expected a fresh destination')
    build(Path(sys.argv[1]))
