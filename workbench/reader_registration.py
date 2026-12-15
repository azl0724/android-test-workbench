"""One attempt, one fixed operation. No user-selected trust inputs."""
import os
import secrets
import threading
import time

from . import software_boot as software, station_deployment as dep
from .device_lease import DeviceLease, LeaseBlocked, operator_root
from .reader_config import SCOPE


def _require(ok):
    if not ok:
        raise LeaseBlocked('guest_original_resource_binding')


def _identity(path, directory=False):
    st = path.lstat()
    DeviceLease.private(st, directory=directory)
    return (st.st_dev, st.st_ino) if directory else (
        st.st_dev, st.st_ino, st.st_ctime_ns, st.st_mtime_ns, st.st_size)


def _operation(component, qt):
    _require(type(component) is bool and type(qt) is bool and (not component or qt))
    return ('user0-launcher-component' if component else SCOPE['operation'],
            'qt' if qt else 'platform-tools')


class _Attempt:
    def __init__(self, enrolled, roots, operation, profile, end_ns):
        self.enrollment = enrolled
        self.roots = roots
        self.operation = operation
        self.end = end_ns / 1e9
        self.owner = (os.getpid(), threading.get_ident())
        self.used = False
        self.directory = operator_root()
        self.identity = _identity(self.directory, True)
        self.responses = []
        resource, grant, _, image, pin, policy, _, _ = enrolled
        self.body = dep._encode(['workbench.original-reader/2', SCOPE['task'],
            SCOPE['authorization'], SCOPE['package'], *operation, resource, grant,
            image, pin, policy, dep._sha(os.fsencode(profile['runtime']['sdk'])),
            secrets.token_hex(32), end_ns])

    def check(self):
        resource, grant, public, _, _, policy, generation, host = self.enrollment
        _require(self.owner == (os.getpid(), threading.get_ident()) and time.monotonic() < self.end)
        _require(host.enrollment() == (resource, grant, public))
        generation.commit(self.end)
        _require(policy in dep._RELEASE_POLICY and software._ROOTS.get(policy) == self.roots)
        _require(self.identity == _identity(self.directory, True))
        for path, stamp in self.responses:
            _require(_identity(path) == stamp)
        _require(time.monotonic() < self.end)

    def decide(self, body):
        self.check()
        name = 'reader-' + dep._sha(body)
        request = self.directory / (name + '.request')
        response = self.directory / (name + '.approval')
        fd = os.open(request, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'wb') as f:
            f.write(body)
            f.flush()
            os.fsync(f.fileno())
        while True:
            self.check()
            try:
                stamp = _identity(response)
                break
            except FileNotFoundError:
                time.sleep(dep._budget(self.end, cap=0.05))
        self.responses.append((response, stamp))
        fd = os.open(response, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as f:
            st = os.fstat(fd)
            DeviceLease.private(st)
            _require((st.st_dev, st.st_ino) == stamp[:2])
            proof = f.read(148)
        # Only signatures cross back. Reconstruct both domain-separated
        # messages from this process's immutable request, never from a reply.
        for tag, point in zip((b'WRC2', b'WRA2'), self.roots, strict=True):
            _require(proof and 8 <= proof[0] <= 72 and len(proof) > proof[0])
            n = proof[0]
            dep._verify(software.pem(point), tag + body, proof[1:n+1],
                        lambda: dep._budget(self.end))
            proof = proof[n+1:]
        _require(not proof)
        self.check()

    def bind_recovery(self, lock, state, digest):
        _require(self.used and self.operation == _operation(True, True)
                 and len(self.responses) == 1)
        self.decide(dep._encode(['workbench.original-reader.recovery/2',
                                 dep._sha(self.body), lock, state, digest]))

    def claim(self, lease, *, component, qt):
        _require(not self.used and self.operation == _operation(component, qt)
                 and lease.directory == self.directory and lease.key == self.enrollment[0])
        self.used = True
        self.check()
        if not component:
            lease.bind_station()
            key = lease.verification_key
            self.decide(dep._encode(['workbench.original-reader.lock/2', dep._sha(self.body), key]))
            lease.check_station()
            with lease.verification_claim('reader:' + dep._sha(self.body), dep._sha(self.body),
                                          self.end, time.monotonic):
                self.check()


def authorize(profile, *, component, qt):
    end_ns = time.monotonic_ns() + 30_000_000_000
    end = end_ns / 1e9
    try:
        enrolled = dep._enrollment(end)
        resource, grant, public, _, _, policy, generation, _ = enrolled
        _require(resource == dep._sha(profile['serial'].encode('ascii')))
        roots = software.enrolled(policy, grant, public, generation.proof[0], end, reader=True)
        _require(roots is not None)
        attempt = _Attempt(enrolled, roots, _operation(component, qt), profile, end_ns)
        attempt.decide(attempt.body)
        return attempt
    except LeaseBlocked:
        raise
    except (ValueError, OSError, TypeError, KeyError) as exc:
        raise LeaseBlocked('guest_original_resource_unverified') from exc
