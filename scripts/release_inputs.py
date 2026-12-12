"""Offline review copies only. Never enroll, approve or execute received bytes."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

from scripts import build_observer_apk, build_station_host


ROOT = build_station_host.ROOT
APK = 'observer-unsigned.apk'
HOST = 'workbench-host'
INDEX = 'measurements.json'
BLOCKED = dict(release_envelope='missing', release_policy=False, station_builtin=True,
               custodian_linked=False, status='blocked')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def measurements(files, worker, deployment, payload):
    if (not re.fullmatch('[0-9a-f]{64}', worker) or deployment != BLOCKED
            or not re.fullmatch('[0-9a-f]{64}', payload)):
        raise ValueError('review_build_metadata')
    with zipfile.ZipFile(io.BytesIO(files[APK])) as apk:
        if (sorted(apk.namelist()) != ['AndroidManifest.xml', 'classes.dex', 'resources.arsc']
                or b'APK Sig Block 42' in files[APK]):
            raise ValueError('unexpected_observer_package')
        dex = sha(apk.read('classes.dex'))
    return json.dumps({
        'format': 'workbench.review-inputs/1', 'deployment': deployment,
        'payload_index_sha256': payload,
        'purpose': 'offline review only; not a release preimage or authorization',
        'files_sha256': {name: sha(data) for name, data in files.items()},
        'observer_dex_sha256': dex, 'build_python_sha256': worker,
    }, sort_keys=True, indent=2).encode('ascii') + b'\n'


def verify(path, expected):
    # Anchor to the separately delivered archive digest, not its own index.
    raw = path.read_bytes()
    if sha(raw) != expected:
        raise ValueError('review_archive_digest')
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if sorted(archive.namelist()) != sorted([APK, HOST, INDEX]):
            raise ValueError('review_archive_members')
        index = archive.read(INDEX)
        files = {name: archive.read(name) for name in (APK, HOST)}
        report = json.loads(index)
        if measurements(files, report['build_python_sha256'], report['deployment'],
                        report['payload_index_sha256']) != index:
            raise ValueError('review_measurement_mismatch')
    print(index.decode('ascii'), end='')


def prepare(out, sdk):
    out.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        root = Path(tmp).resolve()
        image = root/'host'/HOST
        subprocess.run([sys.executable, '-I', '-S', ROOT/'scripts/build_station_host.py',
                        image.parent], check=True, timeout=120)
        preflight = subprocess.run([image, '--check-deployment'], cwd='/', env={},
                                   capture_output=True, timeout=10)
        print('check-deployment exit', preflight.returncode)
        deployment = json.loads(preflight.stdout)
        if preflight.returncode != 2 or deployment != BLOCKED:
            raise ValueError('expected_unenrolled_build')
        apk = build_observer_apk.build(root/'android', sdk)
        check = subprocess.run([sdk/'build-tools/34.0.0/apksigner', 'verify', apk],
                               capture_output=True, timeout=30)
        if check.returncode != 1 or b'Missing META-INF/MANIFEST.MF' not in check.stdout+check.stderr:
            raise ValueError('expected_unsigned_observer')
        files = {APK: apk.read_bytes(), HOST: image.read_bytes()}
        worker = sha(Path(sys.executable).resolve().read_bytes())
        # The new host has just verified this exact payload against its embedded list.
        payload = image.parent/'payload'
        entries = {p.relative_to(payload).as_posix(): sha(p.read_bytes())
                   for p in payload.rglob('*') if p.is_file() and not p.is_symlink()}
        payload_digest = sha(json.dumps(entries, sort_keys=True, separators=(',', ':')).encode('ascii'))
        index = measurements(files, worker, deployment, payload_digest)
        # No runnable installation, payload, policy file or ambient directory scan.
        path = root/'review-inputs.zip'
        with zipfile.ZipFile(path, 'x') as archive:
            for name, data in [*files.items(), (INDEX, index)]:
                archive.writestr(zipfile.ZipInfo(name), data)
        digest = sha(path.read_bytes())
        verify(path, digest)
        os.link(path, out/path.name)
        print('review archive sha256', digest)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    build = commands.add_parser('prepare')
    build.add_argument('--sdk', required=True, type=Path)
    build.add_argument('output', type=Path)
    check = commands.add_parser('verify')
    check.add_argument('archive', type=Path)
    check.add_argument('--sha256', required=True)
    args = parser.parse_args()
    if args.command == 'prepare':
        prepare(args.output, args.sdk)
    else:
        verify(args.archive, args.sha256)
