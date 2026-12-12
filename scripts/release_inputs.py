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


def _blocked(value):
    return (type(value) is dict and value == BLOCKED and
            all(type(value[k]) is type(v) for k, v in BLOCKED.items()))


def measurements(data, host, worker, deployment, payload):
    if (not _blocked(deployment) or not all(isinstance(v, str) and
            re.fullmatch('[0-9a-f]{64}', v) for v in (host, worker, payload))):
        raise ValueError('review_build_metadata')
    with zipfile.ZipFile(io.BytesIO(data)) as apk:
        if (sorted(apk.namelist()) != ['AndroidManifest.xml', 'classes.dex', 'resources.arsc']
                or b'APK Sig Block 42' in data or apk.testzip()):
            raise ValueError('unexpected_observer_package')
        dex = sha(apk.read('classes.dex'))
    return json.dumps({
        'format': 'workbench.review-inputs/2', 'deployment': deployment,
        'local_only_host_sha256': host,
        'payload_index_sha256': payload,
        'purpose': 'offline review only; not a release preimage or authorization',
        'files_sha256': {APK: sha(data)},
        'observer_dex_sha256': dex, 'build_python_sha256': worker,
    }, sort_keys=True, indent=2).encode('ascii') + b'\n'


def _pack(data, index):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        for name, value in ((APK, data), (INDEX, index)):
            archive.writestr(zipfile.ZipInfo(name), value)
    return buffer.getvalue()


def verify(path, expected):
    # Anchor to the separately delivered archive digest, not its own index.
    raw = path.read_bytes()
    if sha(raw) != expected:
        raise ValueError('review_archive_digest')
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if sorted(archive.namelist()) != sorted([APK, INDEX]):
            raise ValueError('review_archive_members')
        index = archive.read(INDEX)
        data = archive.read(APK)
        report = json.loads(index)
        if (measurements(data, report['local_only_host_sha256'], report['build_python_sha256'],
                         report['deployment'], report['payload_index_sha256']) != index
                or raw != _pack(data, index)):
            raise ValueError('review_measurement_mismatch')
    print(index.decode('ascii'), end='')


def _check_host(image, seal):
    if build_station_host.snapshot(image) != seal:
        raise ValueError('review_host_changed')


def _check_android(apk, checked, dex):
    stamps = []
    for path, expected in ((apk, sha(checked)), (apk.parent/'observed/classes.dex', dex)):
        actual, stamp = build_station_host._file(path)
        if actual != expected:
            raise ValueError('review_android_changed')
        stamps.append(stamp)
    return stamps


def prepare(out, sdk):
    out.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        root = Path(tmp).resolve()
        image = root/'host'/HOST
        log = subprocess.check_output([sys.executable, '-I', '-S', ROOT/'scripts/build_station_host.py',
                                       image.parent], timeout=120)
        record, = [line for line in log.splitlines() if line.startswith(b'station-build-seal ')]
        seal = json.loads(record.split(b' ', 1)[1])
        _check_host(image, seal)
        preflight = subprocess.run([image, '--check-deployment'], cwd='/', env={},
                                   capture_output=True, timeout=10)
        print('check-deployment exit', preflight.returncode)
        deployment = json.loads(preflight.stdout)
        if preflight.returncode != 2 or not _blocked(deployment):
            raise ValueError('expected_unenrolled_build')
        _check_host(image, seal)
        apk, checked, dex = build_observer_apk.checked_build(root/'android', sdk)
        android = _check_android(apk, checked, dex)
        check = subprocess.run([sdk/'build-tools/34.0.0/apksigner', 'verify', apk],
                               capture_output=True, timeout=30)
        if check.returncode != 1 or b'Missing META-INF/MANIFEST.MF' not in check.stdout+check.stderr:
            raise ValueError('expected_unsigned_observer')
        if _check_android(apk, checked, dex) != android:
            raise ValueError('review_android_generation')
        index = measurements(checked, seal['host'], seal['worker'], deployment, seal['payload'])
        if json.loads(index)['observer_dex_sha256'] != dex:
            raise ValueError('review_dex_changed')
        raw = _pack(checked, index)
        path = root/'review-inputs.zip'
        with path.open('xb') as stream:
            stream.write(raw)
        digest = sha(raw)
        verify(path, digest)
        _check_host(image, seal)
        if _check_android(apk, checked, dex) != android:
            raise ValueError('review_android_generation')
        if build_station_host._file(path)[0] != digest:
            raise ValueError('review_archive_changed')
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
