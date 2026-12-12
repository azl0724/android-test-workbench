"""Offline packaging of the detached observer only. No launch or signing."""
import argparse
import hashlib
import io
from pathlib import Path
import subprocess
import zipfile

from scripts.build_runner_source import SOURCE, compile_observer, digest


def checked_build(out, sdk):
    out.mkdir(mode=0o700)
    tools = sdk / 'build-tools/34.0.0'
    dex_hash = compile_observer(out, sdk, service=True)
    dex = out / 'observed/classes.dex'
    manifest = SOURCE.parent / 'observer/AndroidManifest.xml'
    linked = out / 'resources.zip'
    subprocess.run([tools/'aapt2','link','-I',sdk/'platforms/android-34/android.jar',
                    '--manifest',manifest,'-o',linked],check=True,timeout=30)
    raw = out / 'unaligned.zip'
    with zipfile.ZipFile(linked) as resources, zipfile.ZipFile(raw,'x') as target:
        if sorted(resources.namelist()) != ['AndroidManifest.xml','resources.arsc']:
            raise ValueError('unexpected_observer_resources')
        contents = {name: resources.read(name) for name in sorted(resources.namelist())}
        contents['classes.dex'] = dex.read_bytes()
        if hashlib.sha256(contents['classes.dex']).hexdigest() != dex_hash:
            raise ValueError('observer_payload_changed')
        for name, data in contents.items():
            target.writestr(zipfile.ZipInfo(name),data)
    apk = out / 'observer-unsigned.apk'
    subprocess.run([tools/'zipalign','4',raw,apk],check=True,timeout=30)
    before = apk.lstat()
    checked = apk.read_bytes()
    subprocess.run([tools/'zipalign','-c','4',apk],check=True,timeout=30)
    after = apk.lstat()
    if (before.st_dev, before.st_ino, before.st_ctime_ns) != (after.st_dev, after.st_ino, after.st_ctime_ns):
        raise ValueError('observer_build_changed')
    with zipfile.ZipFile(io.BytesIO(checked)) as artifact:
        if (sorted(artifact.namelist()) != sorted(contents)
                or any(artifact.read(name) != data for name, data in contents.items())
                or checked != apk.read_bytes() or digest(dex) != dex_hash):
            raise ValueError('observer_payload_changed')
    print('observer dex sha256:',dex_hash)
    print('unsigned observer apk sha256:',hashlib.sha256(checked).hexdigest())
    return apk, checked, dex_hash


def build(out, sdk):
    return checked_build(out, sdk)[0]


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sdk',type=Path,required=True)
    parser.add_argument('output',type=Path)
    args = parser.parse_args()
    build(args.output,args.sdk)
    print('Review only: private bound service; no approved owner or live channel.')
