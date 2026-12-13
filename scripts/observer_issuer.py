"""Private offline observer input. Never execute the supplied launcher."""
from pathlib import Path
from tempfile import TemporaryDirectory
import re
import shutil
import stat
import subprocess
import time

from scripts.build_station_host import _file
from workbench import station_deployment as dep


def _require(ok):
    if not ok:
        raise ValueError('observer_issuer_unverified')


def _envelope(data):
    _require(140 < len(data) <= 9356 and data[:8] == b'WBREL001')
    k, s = int.from_bytes(data[8:10], 'big'), int.from_bytes(data[10:12], 'big')
    _require(0 < k <= 8192 and 0 < s <= 1024 and len(data) == 140+k+s
             and re.fullmatch(b'[0-9a-f]{128}', data[12:140]))
    return (data[140:140+k], data[12:76].decode('ascii'),
            data[76:140].decode('ascii'), data[140+k:])


def _compatible(der, deadline):
    _require(0 < len(der) <= 8192)
    root = Path(__file__).resolve().parents[1]
    with TemporaryDirectory() as classes:
        def run(tool, *args, data=b''):
            binary = shutil.which(tool)
            _require(binary)
            result = subprocess.run([binary, *args], cwd=classes, input=data,
                                    env={'LC_ALL': 'C'}, capture_output=True,
                                    timeout=dep._budget(deadline, cap=6))
            _require(result.returncode == 0)
        run('javac', '--release', '11', '-proc:none', '-d', classes,
            root/'adapters/android/observer/RedemptionProof.java',
            root/'scripts/CheckObserverIssuer.java')
        run('java', '-cp', classes, 'workbench.runner.CheckObserverIssuer', data=der)
    dep._budget(deadline)


def approved_spki(root):
    # Neither the input directory nor an unsigned key may select a root.
    if not dep._RELEASE_POLICY:
        raise ValueError('observer_release_policy_missing')
    _require(stat.S_ISDIR(root.lstat().st_mode))
    inputs = {}

    def read(name, size):
        path = root/name
        _require(0 < path.lstat().st_size <= size)
        inputs[path] = _file(path)
        data = path.read_bytes()
        _require(dep._sha(data) == inputs[path][0] and len(data) <= size)
        return data

    release, scope, pin, signature = _envelope(read('station-release.v1', 9356))
    policy = (dep._sha(release), scope)
    _require(policy in dep._RELEASE_POLICY)
    image_path = root/'workbench-host'
    inputs[image_path] = _file(image_path)
    image = inputs[image_path][0]
    deadline = time.monotonic()+10
    dep._verify(release, dep._encode([*dep._RELEASE, *policy, image, pin]),
                signature, lambda: dep._budget(deadline))
    public = read('issuer.pem', 8192)
    resource = read('resource.sha256', 64).decode('ascii')
    grant = read('grant', 640).decode('utf-8')
    _require(re.fullmatch('[0-9a-f]{64}', resource) and grant.strip() and len(grant) <= 160
             and public.startswith(b'-----BEGIN PUBLIC KEY-----\n'))
    fields = [dep._sha(public), resource, grant]
    _require(scope == dep._sha(dep._encode([*dep._DOMAIN, *fields]))
             and pin == dep._sha(dep._encode([*dep._DOMAIN, image, *fields])))
    der = subprocess.run(['/usr/bin/openssl','pkey','-pubin','-pubout','-outform','DER'],
                         input=public,env={'LC_ALL':'C'},capture_output=True,check=True,
                         timeout=dep._budget(deadline)).stdout
    _require(0 < len(der) <= 8192 and dep._sha(der) != dep._key_identity(release, deadline))
    _compatible(der, deadline)
    _require(all(_file(path) == stamp for path, stamp in inputs.items())
             and policy in dep._RELEASE_POLICY)
    dep._budget(deadline)
    return der, policy, image, pin
