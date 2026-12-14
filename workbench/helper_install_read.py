"""One attended comparison of installed bytes. Never a site or install grant."""
import json
import os
import re
import select
import struct
import sys
import time
from pathlib import Path

from . import local_operator as op, station_deployment as dep
from .component_commit import _Attempt, _FAIL, _InvalidPublication, observe_and_publish
from .component_journal import _Trace
from .deployment_identity import _BUILDS, _stamps, android_set
from .device_lease import DeviceLease
from .guest_baseline import _recv, _remaining
from .lease_recovery import _locked_original

_NAMES = tuple(b.package for b in _BUILDS) + ('workbench.diagnostics.observer',)

# No argument, package, path or command from the invocation. PM filters by
# substring: allow the exact test sibling, never export other list entries.
_SCRIPT = r"""set -o pipefail || exit 50
current(){ u=$(am get-current-user | base64) && [ "$u" = MAo= ]; }
listed(){
    cmd package list packages --user 0 -U "$@" "$p" |
    awk -v p="package:$p" '
      $1==p {if (++n!=1 || NF!=2 || $2!~/^uid:[1-9][0-9]*$/) exit 1; print substr($2,5); next}
      p=="package:io.appium.uiautomator2.server" && $1==p".test" {next}
      {exit 1}'
}
sample(){
    id=$(listed) || return 1
    known=$(listed -u) && [ "$id" = "$known" ] || return 1
    path=$(cmd package path --user 0 "$p")
    rc=$?
    if [ -z "$id" ]; then
        [ "$rc" = 1 ] && [ -z "$path" ] && printf 'absent'
        return
    fi
    [ "$rc" = 0 ] || return 1
    file=${path#package:}
    [ "$file" != "$path" ] || return 1
    case "$file" in *[!a-zA-Z0-9_./=~-]*) return 1;; esac
    printf '%s\n' "$file" | awk -F/ -v p="$p-" '
      NF==6 && $1=="" && $2=="data" && $3=="app" && $4~/^~~[A-Za-z0-9_=-]+$/ &&
      index($5,p)==1 && substr($5,length(p)+1)~/^[A-Za-z0-9_=-]+$/ && $6=="base.apk" {ok++}
      END {if(NR!=1 || ok!=1) exit 1}' || return 1
    [ -f "$file" ] && [ ! -L "$file" ] && printf '%s %s' "$id" "$file"
}
observe(){
    before=$(sample) || return 1
    if [ "$before" = absent ]; then
        result=absent
    else
        file=${before#* }
        digest=$(sha256sum < "$file") || return 1
        result="${before%% *} ${digest%% *}"
    fi
    after=$(sample) && [ "$before" = "$after" ] && printf '%s' "$result"
}
for p in io.appium.uiautomator2.server io.appium.uiautomator2.server.test io.appium.settings workbench.diagnostics.observer; do
    current || exit 51
    row=$(observe) || row=unknown
    current || exit 51
    printf '%s %s\n' "$p" "$row"
done"""
_SERVICE = ('shell,v2,raw:' + _SCRIPT).encode('ascii')


def _require(ok):
    if not ok:
        raise ValueError('helper_install_unverified')


def _parse(data):
    rows = data.decode('ascii').split('\n')
    _require(len(rows) == 5 and not rows.pop())
    result = {}
    for name, row in zip(_NAMES, rows):
        fields = row.split(' ')
        _require(fields[0] == name)
        if fields[1:] in (['absent'], ['unknown']):
            result[name] = {'state': fields[1]}
        else:
            _require(len(fields) == 3 and re.fullmatch('1[0-9]{4}', fields[1])
                     and re.fullmatch('[0-9a-f]{64}', fields[2]))
            result[name] = {'state': 'present', 'uid': int(fields[1]), 'apk': fields[2]}
    return result


def _read(sock, end):
    _require(_recv(sock, 4, end) == b'OKAY')
    data = bytearray()
    for _ in range(64):
        kind, size = struct.unpack('<BI', _recv(sock, 5, end))
        if kind == 1 and 0 < size <= 512 - len(data):
            data.extend(_recv(sock, size, end))
        elif kind == 2 and not size:
            continue
        elif kind == 3 and size == 1 and _recv(sock, 1, end) == b'\0':
            sock.settimeout(_remaining(end))
            _require(not sock.recv(1))
            return _parse(data)
        else:
            break
    raise ValueError('helper_install_invalid_frame')


class _InstallRead(_Attempt):
    _frame = f'{len(_SERVICE):04x}'.encode() + _SERVICE
    _read_result = staticmethod(_read)


def compare(samples, expected):
    android_set(expected)
    stock = {b.package: b for b in _BUILDS}
    uids = [item['uid'] for item in samples.values() if 'uid' in item]
    result = {}
    for name, digest, signer in expected:
        sample = samples[name]
        state = 'unverified'
        cert = None
        if sample['state'] == 'absent':
            state = 'absent_user0'
        elif sample['state'] == 'present' and uids.count(sample['uid']) == 1:
            if sample['apk'] == digest:
                state, cert = 'installed_match', signer
            elif name in stock and sample['apk'] == stock[name].sha256:
                cert = stock[name].artifact_signer
                if cert != signer:
                    state = 'signer_incompatible'
        result[name] = dict(sample, comparison=state, signer_from_pinned_bytes=cert)
    return result

_FILES = ('CONFIG', 'JOURNAL', 'RECEIPT', 'PROFILE', 'TASK', 'issuer.pem',
          'installed-set.json', 'review.json')


def inputs(root, pin, end):
    DeviceLease.private(root.lstat(), directory=True)
    paths = tuple(root / name for name in _FILES)
    stamps = _stamps(paths, end)
    raw = op._private(paths[-1], 8192)
    row = json.loads(raw)
    _require(dep._sha(raw) == pin and raw == dep._encode(row) and type(row) is list
             and len(row) == 8 and row[0] == 'workbench.foreground-site/1')
    binding = op.source(*paths[:3], initial=True)
    profile, intent = op.inputs(binding, *paths[3:5])
    _require(profile.get('_initial_only') is True and row[2:6] ==
             [binding[0], binding[2], intent, dep._sha(op._private(paths[5], 8192))]
             and type(row[6]) is int and 0 < row[6] < 2**63
             and dep._encode(row[6:]) == dep._encode(json.loads(op._private(paths[6], 8192))))
    android_set(row[7])

    def current():
        DeviceLease.private(root.lstat(), directory=True)
        _require(stamps == _stamps(paths, end))

    current()
    return profile['serial'], row[7], current


def _terminal(receipt, end, check):
    # Never buffer a successful verdict in Python for a later flush. Even a
    # complete line can arrive late: the link is pending until the caller gets
    # the dedicated process exit after post-write validation.
    wire = dep._encode(receipt) + b'\n'
    _require(len(wire) <= 512)
    fd = sys.stdout.fileno()
    check()
    _require(select.select([], [fd], [], _remaining(end))[1])
    check()
    _remaining(end)
    _require(os.write(fd, wire) == len(wire))
    _remaining(end)
    check()
    _remaining(end)


def run(pin, *, check_only):
    from .first_site import enabled
    from . import _mac_attended as native
    _require(enabled() and not dep._RELEASE_POLICY and callable(native.perform_install_read)
             and callable(native.console_session))
    root = Path(sys.executable).parent
    DeviceLease.private(root.lstat(), directory=True)
    end = time.monotonic() + 25
    serial, rows, current = inputs(root / 'helper-inputs', pin, end)
    lease = DeviceLease(serial)
    with _locked_original(lease) as (_, _, stable, _, _, raw):
        def guard():
            stable()
            current()

        # Reservation is exclusive even across launches of the same build.
        intent = lease.directory / ('install-read-' + pin + '.intent')
        output = intent.with_suffix('.candidate')
        guard()
        _require(not intent.exists() and not output.exists())
        if check_only:
            _terminal({'status': 'prepared_only', 'packages': 4, 'seconds': 25,
                       'quarantine': 'retained', 'approval': 'not_requested'}, end, guard)
            return 0
        request = dep._encode(dict(schema='helper-install-read/1', review=pin,
                                  resource=lease.key, state=dep._sha(raw),
                                  command=dep._sha(_SERVICE), at_ns=time.time_ns()))
        trace = _Trace()
        op._publish(intent, request)
        baseline = _stamps((intent,), end)
        _require(op._private(intent, 4096) == request)

        def active():
            guard()
            _require(baseline == _stamps((intent,), end))

        def save(record, last_check):
            if record['status'] == 'observed':
                record['fields']['helpers'] = compare(record['fields']['helpers'], rows)
            data = dep._encode(dict(intent=dep._sha(request), quarantine='retained',
                                    kind='candidate', trace=trace.snapshot(), record=record))
            last_check()
            target = output if record['status'] == 'observed' else intent.with_suffix('.failure')
            op._publish(target, data)
            _require(op._private(target, 16384) == data)
            last_check()
            if record['status'] == 'observed':
                def confirm():
                    last_check()
                    active()
                try:
                    _terminal(dict(status='pending', quarantine='retained',
                                   candidate_sha256=dep._sha(data)), end, confirm)
                except _FAIL as exc:
                    # Route delivery uncertainty through the original failure
                    # journal, not back through selection or the output writer.
                    raise _InvalidPublication from exc

        result = observe_and_publish(serial, lease.key, active, save,
                                     stage=trace, read_end=end, install_read=True)
        # No terminal re-send, including on an ambiguous or short write.
        _require(result['status'] == 'observed')
        active()
        _remaining(end)
        return 20  # observed only; quarantine retained
