"""Build the owner's frozen CPython service archive and a no-input public check."""
import hashlib
import json
import marshal
from pathlib import Path
import platform
import subprocess
import sys
import sysconfig
import tempfile


ROOT = Path(__file__).resolve().parents[1]
MAC = ROOT/'adapters/macos'
MODULES = ('__init__','helper_admission','guest_baseline','station_deployment',
           'station_receipt','device_lease','custody_server','custody_journal',
           'lifecycle_evidence','driver_runtime','mac_guest_preflight',
           'deployment_identity','owner_activation','custody_receiver','custody_issuer','custody_service',
           'software_boot','local_operator')


def freeze(header, root=ROOT):
    items = []
    sources = {}
    stdlib = Path(sys.base_prefix).resolve()/'lib/python3.12'
    with header.open('x',encoding='ascii') as out:
        print('#define WB_STDLIB L'+json.dumps(str(stdlib)),file=out)
        print('#define WB_DYNLOAD L'+json.dumps(str(stdlib/'lib-dynload')),file=out)
        print('#if !defined(WB_CHECK_SERVICE) && !defined(WB_OWNER_MAIN)',file=out)
        for n,name in enumerate(MODULES):
            path = root/'workbench'/(name+'.py')
            if path.is_symlink() or not path.is_file():
                raise ValueError('custody_service_source')
            data = path.read_bytes()
            sources[name] = hashlib.sha256(data).hexdigest()
            code = compile(data,'workbench/'+path.name,'exec',dont_inherit=True)
            raw = marshal.dumps(code)
            print(f'static const unsigned char code{n}[] = {{',file=out)
            for i in range(0,len(raw),32):
                print(','.join(map(str,raw[i:i+32]))+',',file=out)
            print('};',file=out)
            module = 'workbench' if n==0 else 'workbench.'+name
            items.append(f'{{"{module}",code{n},sizeof code{n},{int(n==0)},NULL}},')
        print('static const struct _frozen modules[] = {',*items,'{0}};',sep='\n',file=out)
        print('#endif',file=out)
    return sources


def build(out, *, review=None, software=False, directory_first=False, development=False):
    if (sys.platform!='darwin' or platform.machine()!='arm64' or sys.version_info[:2]!=(3,12)
            or not sys.flags.isolated or not sys.flags.no_site):
        raise SystemExit('requires isolated arm64 macOS CPython 3.12')
    review_only = review is not None
    source = review.root if review_only else ROOT
    mac = source/'adapters/macos'
    out.mkdir(mode=0o700)
    env = {'PATH':'/usr/bin:/bin','LC_ALL':'C','ZERO_AR_DATE':'1'}
    def tool(*args):
        if review_only:
            review.check()
        subprocess.run(['/usr/bin/xcrun',*args],env=env,check=True,timeout=45)
        if review_only:
            review.check()
    with tempfile.TemporaryDirectory(dir=out if review_only else None) as temp:
        tmp = Path(temp)
        if review_only:
            env['TMPDIR'] = temp
        header = tmp/'custody_frozen.h'
        sources = freeze(header,source)
        if review_only:
            review.track(header)
        cc = ['clang','-arch','arm64','-Wall','-Werror','-I'+sysconfig.get_path('include'),
              '-I'+temp]
        peer,service = tmp/'peer.o',tmp/'service.o'
        if development and not directory_first:raise ValueError('development_first_mode')
        tool(*cc,*(['-DWB_FIRST_DEV_PEER'] if development else []),
             '-c',mac/'custody_receiver.c','-o',peer)
        if review_only:
            review.track(peer)
        tool(*cc,'-c',mac/'custody_service.c','-o',service)
        if review_only:
            review.track(service)
        archive = out/'libWBCustodyService.a'
        tool('libtool','-static','-o',archive,peer,service)
        if review_only:
            review.track(archive)
        (out/'custody_service.h').write_bytes((mac/'custody_service.h').read_bytes())
        owner = out/'workbench-custody-owner'
        flags = ['-Wl,-no_adhoc_codesign'] if review_only else []
        if software:
            flags.append('-DWB_LOCAL_TEST_V2')
        if directory_first:
            if not software or not review_only:raise ValueError('directory_first_mode')
            flags.append('-DWB_LOCAL_FIRST_DIRECTORY')
        tool(*cc,*flags,'-DWB_OWNER_MAIN','-fobjc-arc',mac/'custody_owner.m',archive,
             Path(sys.base_prefix)/'Python','-framework','Security','-framework','Foundation',
             '-framework','LocalAuthentication','-o',owner)
        if review_only:
            owner.chmod(0o600)
            return hashlib.sha256(owner.read_bytes()).hexdigest(), sources
        check = out/'check-custody-service'
        tool(*cc,'-DWB_CHECK_SERVICE',MAC/'custody_service.c',archive,Path(sys.base_prefix)/'Python',
             '-framework','Security','-framework','CoreFoundation','-o',check)
        for file in (archive,check,owner):
            print(file.name,'sha256',hashlib.sha256(file.read_bytes()).hexdigest())


if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--software-local-test-v2':
        build(Path(sys.argv[2]),software=True)
    elif len(sys.argv)!=2 or sys.argv[1].startswith('-'):
        raise SystemExit('expected a fresh destination')
    else:
        build(Path(sys.argv[1]))
