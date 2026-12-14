"""Compile the product Mac exchange client, without an endpoint or credentials."""
import hashlib
from pathlib import Path
import platform
import subprocess
import sys
import sysconfig
import tempfile


def build(dest, *, development=False, quiet=False):
    if (sys.platform!='darwin' or platform.machine()!='arm64' or sys.version_info[:2]!=(3,12)
            or not sys.flags.isolated or not sys.flags.no_site):
        raise SystemExit('use macOS arm64 python3.12 -I -S scripts/build_exchange_object.py DEST')
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0,str(root))
    from scripts.station_exchange import _object
    dest.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp)/'exchange.o'
        subprocess.run(['/usr/bin/xcrun','clang','-arch','arm64','-Wall','-Werror',
                        *(['-DWB_FIRST_DEV_PEER'] if development else []),
                        '-I'+sysconfig.get_path('include'),'-DWB_MANAGED_CUSTODIAN',
                        '-c',root/'adapters/macos/station_exchange.c','-o',output],
                       env={'PATH':'/usr/bin:/bin','LC_ALL':'C'},check=True,timeout=30)
        _object(output)
        data = output.read_bytes()
    with (dest/'exchange.o').open('xb') as f:
        f.write(data)
    if not quiet:print('exchange.o sha256',hashlib.sha256(data).hexdigest())


if __name__=='__main__':
    if len(sys.argv)!=2:
        raise SystemExit('expected a fresh destination')
    build(Path(sys.argv[1]))
