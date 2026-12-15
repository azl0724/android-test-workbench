"""Offline dependency measurements only. No signing, loading or activation."""
import json
from pathlib import Path
import platform
import re
import subprocess
import sys
import sysconfig

ROOT = Path(__file__).resolve().parents[1]
MODE = '--review-software-approval-local-test'


def require(condition):
    if not condition:
        raise ValueError('review_input')


def linked(text, framework_names):
    # Do not resolve arbitrary load paths from the candidate. Only the running
    # isolated interpreter's known framework is measured separately.
    lines = text.splitlines()
    require(lines and lines[0].endswith(':'))
    system = []
    python = 0
    for line in lines[1:]:
        match = re.fullmatch(r'\t(.+) \(compatibility version [\d.]+, current version [\d.]+\)', line)
        require(match)
        name = match[1]
        if name in framework_names:
            python += 1
        else:
            require(name.startswith(('/System/Library/', '/usr/lib/')) and '..' not in Path(name).parts)
            system.append(name)
    require(python == 1 and system)
    return system


def compare(seal, owner_digest, host_log, owner_log):
    # Original builder receipts are comparison inputs, never trust anchors.
    row, = [s for s in host_log.splitlines() if s.startswith('station-build-seal ')]
    require(row == 'station-build-seal ' + json.dumps(seal, sort_keys=True))
    row, = [s for s in owner_log.splitlines() if s.startswith('workbench-custody-owner ')]
    require(row == 'workbench-custody-owner sha256 ' + owner_digest)


def measure(host, owner, host_log, owner_log):
    from scripts import build_station_host as build

    worker = Path(sys.executable).resolve(strict=True)
    prefix = Path(sys.base_prefix).resolve(strict=True)
    framework = prefix / 'Python'
    alias = Path(sysconfig.get_config_var('PYTHONFRAMEWORKPREFIX')) / 'Python.framework/Versions/3.12/Python'
    require(alias.resolve(strict=True) == framework)
    seal = build.snapshot(host)
    owner_stamp = build._file(owner)
    logs = [build._file(path) for path in (host_log, owner_log)]
    require(all(item[1][4] <= 65536 for item in logs))
    compare(seal, owner_stamp[0], host_log.read_text(), owner_log.read_text())
    library = build._file(framework, worker=True)
    require(str(worker).encode() + b'\0' in host.read_bytes())
    image = owner.read_bytes()
    stdlib = prefix / 'lib/python3.12'
    for path in (stdlib, stdlib / 'lib-dynload'):
        require(path.is_dir() and (str(path) + '\0').encode('utf-32-le') in image)

    links = {}
    for role, path in [('host', host), ('owner', owner), ('worker', worker)]:
        result = subprocess.run(['/usr/bin/otool', '-arch', 'arm64', '-L', str(path)],
                                env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'},
                                capture_output=True, check=True, timeout=10, text=True)
        names = linked(result.stdout, {str(framework), str(alias)})
        links[role] = {'system_count': len(names), 'system_names_sha256': build._index(names)}
    require(alias.resolve(strict=True) == framework and build._file(framework, worker=True) == library
            and logs == [build._file(path) for path in (host_log, owner_log)]
            and build._file(owner) == owner_stamp and build.snapshot(host) == seal)
    return {'schema': 'offline-dependency-review/1', 'authorized': False,
            'sha256': {**{key: seal[key] for key in ('host', 'worker', 'payload')},
                       'owner': owner_stamp[0], 'python_framework': library[0]},
            'direct_arm64_links': links,
            'not_verified': ['signatures_and_DR', 'loaded_code_and_import_closure',
                             'independent_approval', 'resource_grant', 'deployment']}


def main(args):
    if (len(args) != 5 or args[0] != MODE or sys.platform != 'darwin'
            or platform.machine() != 'arm64' or sys.version_info[:2] != (3, 12)
            or not (sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode)):
        return 2
    sys.path.insert(0, str(ROOT))
    try:
        host, owner, host_log, owner_log = (Path(arg).absolute() for arg in args[1:])
        report = measure(host / 'workbench-host', owner / 'workbench-custody-owner', host_log, owner_log)
    except (ValueError, OSError, subprocess.SubprocessError, RuntimeError, TypeError):
        print('dependency_measurement_unconfirmed', file=sys.stderr)
        return 2
    finally:
        sys.path.pop(0)
    print(json.dumps(report, sort_keys=True))
    return 0  # Measurement only. Never consumed by the station.


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
