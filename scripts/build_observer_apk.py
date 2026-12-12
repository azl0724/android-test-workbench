"""Offline packaging of the detached observer only. No launch or signing."""
import argparse
from pathlib import Path
import subprocess
import zipfile

from scripts.build_runner_source import SOURCE, compile_observer, digest


def build(out, sdk):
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
        for name in sorted(resources.namelist()):
            target.writestr(zipfile.ZipInfo(name),resources.read(name))
        target.writestr(zipfile.ZipInfo('classes.dex'),dex.read_bytes())
    apk = out / 'observer-unsigned.apk'
    subprocess.run([tools/'zipalign','4',raw,apk],check=True,timeout=30)
    subprocess.run([tools/'zipalign','-c','4',apk],check=True,timeout=30)
    with zipfile.ZipFile(apk) as artifact:
        if artifact.testzip() or artifact.read('classes.dex') != dex.read_bytes():
            raise ValueError('observer_payload_changed')
    print('observer dex sha256:',dex_hash)
    print('unsigned observer apk sha256:',digest(apk))
    return apk


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sdk',type=Path,required=True)
    parser.add_argument('output',type=Path)
    args = parser.parse_args()
    build(args.output,args.sdk)
    print('Review only: private bound service; no approved owner or live channel.')
