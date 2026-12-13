"""Compile only the server-side CPython builtin. Never load it or open a socket."""
import hashlib
from pathlib import Path
import platform
import subprocess
import sys
import sysconfig


def build(dest):
    if (sys.platform!='darwin' or platform.machine()!='arm64' or sys.version_info[:2]!=(3,12)
            or not sys.flags.isolated or not sys.flags.no_site):
        raise SystemExit('requires isolated arm64 macOS CPython 3.12')
    root = Path(__file__).resolve().parents[1]
    dest.mkdir(mode=0o700)
    obj = dest/'custody_receiver.o'
    env = {'PATH':'/usr/bin:/bin','LC_ALL':'C'}
    subprocess.run(['/usr/bin/xcrun','clang','-arch','arm64','-Wall','-Werror',
                    '-I'+sysconfig.get_path('include'),'-c',root/'adapters/macos/custody_receiver.c',
                    '-o',obj],env=env,check=True,timeout=30)
    if subprocess.check_output(['/usr/bin/nm','-gUj',obj],env=env,timeout=10).splitlines()!=[
            b'_PyInit__workbench_custody_peer_v1']:
        raise ValueError('custody_receiver_exports')
    print('receiver builtin sha256',hashlib.sha256(obj.read_bytes()).hexdigest())
    for name in ('custody_receiver','custody_server','station_deployment','station_receipt','device_lease'):
        data = (root/'workbench'/(name+'.py')).read_bytes()
        compile(data,name,'exec')
        print(name,'sha256',hashlib.sha256(data).hexdigest())


if __name__=='__main__':
    if len(sys.argv)!=2:
        raise SystemExit('expected a fresh destination')
    build(Path(sys.argv[1]))
