"""Local read-only build witness. Never authorizes a session or helper stop."""
import hashlib
from contextlib import ExitStack
import os
import re
import select
import struct
import time
from dataclasses import dataclass

from .guest_baseline import ServiceGeneration, _recv, _remaining, _service, wire_guard
from .helper_admission import PACKAGES, _TEST_BASE, _TEST_SIGNER
from .mac_guest_preflight import _open_peer, _peer, _service_owner_generation
from .qt_adb_release import official_qt_adb


# Exact monolithic releases from docs/driver-g0-three-component-contract.md.
# The signer belongs to the byte-pinned artifact. It is NOT an observation
# of PackageManager signing lineage, authorization, or runtime ownership.
@dataclass(frozen=True, slots=True)
class Build:
    package: str
    version: int
    sha256: str
    artifact_signer: str


_BUILDS = (
    Build(PACKAGES[0], 285, 'b0dea678506e4a1d98bd003a3c8842ae2ff119e3d17f63c9d657c2d61d9f198d', _TEST_SIGNER),
    Build(PACKAGES[1], 0, _TEST_BASE, _TEST_SIGNER),
    Build(PACKAGES[2], 203, '0f8de773243d45d2ecd05613e4fcce526d674738b1979212cd2cf5e5fe83f871',
          '6d1150ac03787964b71ff149f36ba730b578d90909dd26629d21f3d9a3772edb'),
)

# Fixed package names only. Reject multi-line path replies (including splits).
# Never emit APK bytes, paths, other packages or arbitrary diagnostic output.
_SCRIPT = r"""set -o pipefail || exit 50
current(){ u=$(am get-current-user) && [ "$u" = 0 ]; }
version(){
    cmd package list packages --user 0 --show-versioncode "$1" |
    awk -v p="package:$1" '$1==p {n++; if(NF!=2 || $2 !~ /^versionCode:[0-9]+$/) exit 1; print substr($2,13)}
        END {if(n!=1) exit 1}'
}
for p in io.appium.uiautomator2.server io.appium.uiautomator2.server.test io.appium.settings; do
    current || exit 51
    v=$(version "$p") || exit 52
    path=$(cmd package path --user 0 "$p") || exit 53
    file=${path#package:}
    [ "$path" != "$file" ] || exit 53
    case "$file" in *[!a-zA-Z0-9_./=~-]*) exit 53;; esac
    printf '%s\n' "$file" | awk -F/ -v p="$p-" '
        NF==6 && $1=="" && $2=="data" && $3=="app" && $4~/^~~[A-Za-z0-9_=-]+$/ &&
        index($5,p)==1 && substr($5,length(p)+1)~/^[A-Za-z0-9_=-]+$/ && $6=="base.apk" {ok++}
        END {if(NR!=1 || ok!=1) exit 1}' || exit 53
    [ -f "$file" ] && [ ! -L "$file" ] || exit 53
    digest=$(sha256sum < "$file") || exit 54
    again=$(cmd package path --user 0 "$p") && [ "$path" = "$again" ] || exit 55
    after=$(version "$p") && [ "$v" = "$after" ] && current || exit 55
    printf '%s %s %s\n' "$p" "$v" "${digest%% *}"
done"""
_SERVICE = 'shell,v2,raw:' + _SCRIPT


def _read(sock, deadline):
    out = bytearray()
    for _ in range(64):
        kind, size = struct.unpack('<BI', _recv(sock, 5, deadline))
        if size > 512 - len(out):
            break
        payload = _recv(sock, size, deadline)
        if kind == 1:
            out.extend(payload)
        elif kind == 2 and not payload:
            continue
        elif kind == 3 and payload == b'\0':
            sock.settimeout(_remaining(deadline))
            if sock.recv(1):
                break
            expected = ''.join(f'{b.package} {b.version} {b.sha256}\n' for b in _BUILDS)
            if out != expected.encode('ascii'):
                raise ValueError('helper_build_mismatch')
            return _BUILDS, bytes(out)
        else:
            break
    raise ValueError('helper_build_unconfirmed')


@dataclass(frozen=True, slots=True)
class Measurement:
    builds: tuple
    generation: ServiceGeneration
    deadline: float

    def validate(self, end):
        with self.generation.sending(end):
            _remaining(end)

    def handoff(self):
        self.validate(self.deadline)


def observe_builds(serial, lease, selection, transport, check, end, *, endpoint=None, runtime=None):
    """Internal additional veto under the already admitted, retained selection."""
    key = lease.verification_key
    if (type(serial) is not str or not re.fullmatch(r'[A-Za-z0-9_.:\[\]-]{1,128}', serial)
            or hashlib.sha256(serial.encode()).hexdigest() != lease.key or not key
            or type(transport) is not int or not 0 < transport < 2**64):
        raise ValueError('helper_build_binding')
    deadline = min(end, time.monotonic() + 15)
    _remaining(deadline)
    generation = _service_owner_generation() if endpoint is None else endpoint.generation
    if type(generation) is not ServiceGeneration:
        raise ValueError('guest_generation_required')
    binding = hashlib.sha256(f'{lease.key}:{key}:{transport}'.encode()).hexdigest()
    with lease.verification_claim('run-builds:' + key, binding, deadline, time.monotonic):
        check(deadline)
        with ExitStack() as stack:
            if endpoint is None:
                exe, stable = stack.enter_context(official_qt_adb())
                image = os.fstat(exe.fileno())
                owner = _peer(selection, image, deadline)
            else:
                sock, stable = stack.enter_context(endpoint.measurement(selection, deadline))

            def live():
                stable()
                check(deadline)
                if endpoint is None and _peer(selection, image, deadline) != owner:
                    raise ValueError('helper_build_owner_changed')
                if not lease.acquired or lease.finished or lease.verification_key != key:
                    raise ValueError('guest_lease_changed')
                _remaining(deadline)

            if endpoint is None:
                sock = stack.enter_context(_open_peer(lease, key, deadline, live))

            def read_measurement():
                def before_send():
                    live()
                    if endpoint is None and _peer(sock, image, deadline) != owner:
                        raise ValueError('helper_build_owner_changed')
                    if select.select([sock], [], [sock], 0) != ([], [], []):
                        raise ValueError('helper_build_unsolicited_reply')

                def final():
                    # No blocking provider calls between this poll and send.
                    ready, _, errors = select.select([selection,sock],[],[selection,sock],0)
                    if selection in ready or selection in errors:
                        raise ValueError('driver_run_selection_changed')
                    if ready or errors:
                        raise ValueError('helper_build_unsolicited_reply')

                guard = wire_guard(lease, key, before_send, generation=generation, final=final,
                                   permission=getattr(check,'permission',None))
                _service(sock, 'host:tport:serial:' + serial, deadline, guard)
                if struct.unpack('=Q', _recv(sock, 8, deadline))[0] != transport:
                    raise ValueError('helper_build_transport_changed')
                _service(sock, _SERVICE, deadline, guard)
                return _read(sock, deadline)
            if runtime is not None:
                from .appium_build_reader import read
                if endpoint is None:
                    raise ValueError('driver_reader_binding')
                result = read(runtime, endpoint.address, transport, _SCRIPT, deadline, read_measurement)
            else:
                result, _ = read_measurement()
            if endpoint is None:
                live()
    # Context exits themselves may invalidate the service or consume the
    # remaining time. No admission decision inside those contexts survives.
    measurement = Measurement(result, generation, deadline)
    check(deadline)
    if not lease.acquired or lease.finished or lease.verification_key != key:
        raise ValueError('guest_lease_changed')
    measurement.handoff()
    return measurement
