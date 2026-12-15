"""Offline packaging of the detached observer only. No launch or signing."""
import argparse
import hashlib
import io
from pathlib import Path
import subprocess
import zipfile

from scripts.build_runner_source import SOURCE, compile_observer
from scripts.build_station_host import _file


def first_der(path, expected):
    from workbench.local_operator import _private
    from workbench.custody_issuer import _point
    from scripts.observer_issuer import _compatible
    import base64
    import time
    public=_private(path,8192)
    if hashlib.sha256(public).hexdigest()!=expected:
        raise ValueError('first_issuer_digest')
    _point(public)
    der=base64.b64decode(b''.join(public.splitlines()[1:-1]),validate=True)
    _compatible(der,time.monotonic()+5)
    return der


def checked_build(out, sdk, *, approved_station=None, software=False, first=None):
    if first is not None:
        if approved_station is not None or software:
            raise ValueError('observer_mode_mismatch')
        anchor=first_der(*first)
    if approved_station is not None:
        from scripts.observer_issuer import approved_spki
        from workbench.software_boot import _ROOTS
        issuer = approved_spki(approved_station)
        if software != (issuer[1] in _ROOTS):
            raise ValueError('observer_mode_mismatch')
    out.mkdir(mode=0o700)
    tools = sdk / 'build-tools/34.0.0'
    dex_hash, dex_id = compile_observer(out, sdk, service=True, measure=_file,
                                       **({'software':True} if software else {}))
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
        if first is not None:
            if first_der(*first)!=anchor:
                raise ValueError('observer_issuer_changed')
            contents['assets/workbench/issuer.spki']=anchor
        if approved_station is not None:
            if approved_spki(approved_station) != issuer:
                raise ValueError('observer_issuer_changed')
            contents['assets/workbench/issuer.spki'] = issuer[0]
            if software:
                current,approval=_ROOTS[issuer[1]]
                if (current==approval or any(len(p)!=65 or p[0]!=4 or not any(p[1:])
                                             for p in (current,approval))):
                    raise ValueError('observer_roots_invalid')
                contents['assets/workbench/local-v2.points']=current+approval
        if hashlib.sha256(contents['classes.dex']).hexdigest() != dex_hash:
            raise ValueError('observer_payload_changed')
        for name, data in contents.items():
            target.writestr(zipfile.ZipInfo(name),data)
    apk = out / 'observer-unsigned.apk'
    subprocess.run([tools/'zipalign','4',raw,apk],check=True,timeout=30)
    apk_hash, apk_id = _file(apk)
    checked = apk.read_bytes()
    subprocess.run([tools/'zipalign','-c','4',apk],check=True,timeout=30)
    if (_file(apk) != (apk_hash, apk_id) or hashlib.sha256(checked).hexdigest() != apk_hash
            or _file(dex) != (dex_hash, dex_id)):
        raise ValueError('observer_build_changed')
    with zipfile.ZipFile(io.BytesIO(checked)) as artifact:
        if (sorted(artifact.namelist()) != sorted(contents)
                or any(artifact.read(name) != data for name, data in contents.items())):
            raise ValueError('observer_payload_changed')
    print('observer dex sha256:',dex_hash)
    print('unsigned observer apk sha256:',apk_hash)
    # Local comparison only. Never put the file identities into review artifacts.
    return apk, checked, dex_hash, (apk_id, dex_id)


def build(out, sdk):
    return checked_build(out, sdk)[0]


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sdk',type=Path,required=True)
    parser.add_argument('--software-local-test-v2',action='store_true')
    parser.add_argument('--first-issuer',nargs=2,metavar=('PUBLIC_PEM','REVIEWED_SHA256'))
    parser.add_argument('--approved-station',type=Path,
                        help='private offline build only: independently approved station inputs')
    parser.add_argument('output',type=Path)
    args = parser.parse_args()
    checked_build(args.output,args.sdk,approved_station=args.approved_station,
                  software=args.software_local_test_v2,
                  first=(Path(args.first_issuer[0]),args.first_issuer[1]) if args.first_issuer else None)
    print('Review only: private bound service; no approved owner or live channel.')
