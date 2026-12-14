"""One detached UiAutomator2 lifecycle on the already selected ADB transport.

No discovery, host port forward, generic proxy or retry. Internal to an admitted
station. Neither the Node peer nor this bridge can grant instance ownership.
"""
from contextlib import contextmanager, ExitStack
import hashlib
import json
import math
import re
import select
import socket
import struct
import threading

from .guest_baseline import _recv, _remaining, _service
from .helper_admission import PACKAGES

# A negative process sample is only a veto check. Neither instance ownership
# nor a successful exit can be derived from pidof, including exit status 1.
_PAIR = f"""shell,v2,raw:
user=$(am get-current-user) && [ "$user" = 0 ] || exit 51
runner=$(pm list instrumentation {PACKAGES[0]}) || exit 52
[ "$runner" = 'instrumentation:{PACKAGES[1]}/androidx.test.runner.AndroidJUnitRunner (target={PACKAGES[0]})' ] || exit 53
for package in {PACKAGES[0]} {PACKAGES[1]}; do
    ids=$(pidof "$package")
    [ "$?" = 1 ] && [ -z "$ids" ] || exit 54
done
user=$(am get-current-user) && [ "$user" = 0 ] || exit 55
echo match"""

# Fixed user and components only. Keep the existing pidof veto. Require
# positive AMS NONEXISTENT answers, not silence or a missing process name.
_OBSERVER='workbench.diagnostics.observer'
# Android 14 PackageManagerShellCommand --uid implies -U. Keep the
# last newline inside a sentinel so extra blank lines are not trimmed.
_UID_READ=r"""
for package in {packages}; do
    packages=$(pm list packages -U --user 0 "$package") || exit 56
    line=$(printf '%s\n' "$packages" | grep -F "package:$package uid:") || exit 56
    number=${{line##*uid:}}
    case "$number" in ''|*[!0-9]*) exit 57;; esac
    [ "$line" = "package:$package uid:$number" ] || exit 58
    unique=$(pm list packages --user 0 --uid "$number" && printf .) || exit 59
    [ "$unique" = "package:$package uid:$number
." ] || exit 60
    state=$(am get-uid-state "$number") || exit 61
    [ "$state" = '20 (NONEXISTENT)' ] || exit 62
    printf '%s %s %s\n' "$package" "$number" "$state"
done
user=$(am get-current-user) && [ "$user" = 0 ] || exit 63
"""
_SUPPORT="""
help=$(am help) || exit 64
case "$help" in *--no-test-api-access*) ;; *) exit 65;; esac
"""
def role_query(initial):
    roles=(*PACKAGES[:2],_OBSERVER) if initial else PACKAGES[:2]
    return _PAIR.removesuffix("echo match")+_SUPPORT+_UID_READ.format(packages=" ".join(roles))


def role_read(sock,end,initial):
    roles=(*PACKAGES[:2],_OBSERVER) if initial else PACKAGES[:2]
    return _idle_reply(sock,end,roles)


def _idle_reply(sock,end,roles):
    raw=bytearray()
    for _ in range(32):
        kind,n=struct.unpack('<BI',_recv(sock,5,end))
        if kind==3:
            _require(n==1 and _recv(sock,1,end)==b'\0')
            sock.settimeout(_remaining(end))
            _require(not sock.recv(1))
            break
        _require(kind==1 and 0<n<=512-len(raw))
        raw.extend(_recv(sock,n,end))
    else:raise ValueError('driver_peer_unverified')
    lines=bytes(raw).split(b'\n')
    _require(len(lines)==len(roles)+1 and lines[-1]==b'')
    ids=[]
    for package,line in zip(roles,lines):
        found=re.fullmatch(re.escape(package.encode())+rb' (1[0-9]{4}) 20 \(NONEXISTENT\)',line)
        _require(found and found[1] not in ids)
        ids.append(found[1])
    _remaining(end)
    return tuple(ids)


_DEVICE = 'tcp:6790'  # UiAutomator2 8.7.3 DEVICE_PORT, not an Appium host port
_CREATE = hashlib.sha256(
    b'{"capabilities":{"firstMatch":[{"platformName":"Android"}],"alwaysMatch":{}}}').hexdigest()


def _require(ok):
    if not ok:
        raise ValueError('driver_peer_unverified')


def _confirmed_match(sock, end):
    out = bytearray()
    for _ in range(12):
        kind, n = struct.unpack('<BI', _recv(sock, 5, end))
        if kind == 3:
            _require(n == 1 and _recv(sock, 1, end) == b'\0' and out == b'match\n')
            sock.settimeout(_remaining(end))
            _require(not sock.recv(1))
            return
        _require(kind == 1 and n <= 6-len(out))
        out.extend(_recv(sock, n, end))
    raise ValueError('driver_peer_unverified')


def _frame(sock, end):
    # Bounded absolute deadline, not a timeout reset by each response byte.
    buf = bytearray()
    while b'\r\n\r\n' not in buf:
        sock.settimeout(_remaining(end))
        chunk = sock.recv(4096 - len(buf))
        _require(chunk)
        buf.extend(chunk)
    head, body = bytes(buf).split(b'\r\n\r\n', 1)
    lines = head.split(b'\r\n')
    fields = {}
    for line in lines[1:]:
        key, sep, value = line.partition(b':')
        key = key.lower()
        _require(sep and re.fullmatch(rb'[a-z0-9-]+', key) and key not in fields
                 and re.fullmatch(rb'[ -~]*', value))
        fields[key] = value.strip()
    _require(not fields.keys() & {b'transfer-encoding', b'content-encoding', b'upgrade'})
    size = fields.get(b'content-length', b'')
    _require(re.fullmatch(rb'0|[1-9][0-9]{0,4}', size) and len(body) <= int(size) <= 65536)
    body += _recv(sock, int(size)-len(body), end)
    return lines[0], fields, body


def _unique(pairs):
    result = dict(pairs)
    _require(len(pairs) == len(result))
    return result


def _response(sock, end, expected):
    status, _, body = _frame(sock, end)
    _require(re.fullmatch(rb'HTTP/1\.1 200 [ -~]*', status))
    try:
        data = json.loads(body.decode('utf-8'), object_pairs_hook=_unique, parse_constant=lambda _: _require(False))
    except (ValueError, RecursionError):
        raise ValueError('driver_peer_unverified') from None
    _require(type(data) is dict and set(data) == {'sessionId', 'value'})
    sid = data['sessionId']
    _require(type(sid) is str and re.fullmatch(r'[a-zA-Z0-9_-]{1,128}', sid))
    _require(expected is None or expected == sid)
    _remaining(end)
    return sid, data['value']


def _answer(sock, end, deleting, expected):
    # Only the Android leg speaks ResponseModel. The private Node pipe
    # receives the minimal value envelope after session correlation.
    _require(bool(expected) if deleting else expected is None)
    sid, value = _response(sock, end, expected)
    if deleting:
        _require(value is None)
        return None, b'{"value":null}'
    _require(value == {'sessionId': sid, 'capabilities': {
        'firstMatch': [{'platformName': 'Android'}], 'alwaysMatch': {}}})
    return sid, json.dumps({'value': {'sessionId': sid}}, separators=(',', ':')).encode()


def _encode(first, body, host=b''):
    return (first + b'\r\n' + host + b'Connection: close\r\nContent-Type: application/json\r\n'
            + b'Content-Length: ' + str(len(body)).encode() + b'\r\n\r\n' + body)


class PeerBridge:
    """Synchronous main-thread handoff. Only the owner gets the child ends."""
    def __init__(self, coordinator, serial, check, end):
        _require(type(serial) is str and re.fullmatch(r'[A-Za-z0-9_.:\[\]-]{1,128}', serial)
                 and hashlib.sha256(serial.encode()).hexdigest() == coordinator.lease.key
                 and coordinator.state == 'after' and coordinator.plan.thread == threading.get_ident())
        self.owner = coordinator
        self.ticket = coordinator.ticket
        self.selected = coordinator.selected
        self.serial, self.check, self.end = serial, check, end
        self.thread = threading.get_ident()
        self.phase = 'unused'
        self.session = None
        self.instance = None
        self.generation = None
        self.attempted = []
        self.dispatch = None
        self.observations = None
        self.outer_session = None
        self.control = None
        self.lifecycle = 'unused'
        self.delete_receipt = 'unused'

    @contextmanager
    def child_pipes(self):
        """The only complete descriptor set for the detached Appium child."""
        _require(all(callable(getattr(self.ticket, name, None)) for name in
                     ('launch_peer', 'peer_instance', 'owns_peer', 'confirm_peer_delete',
                      'observe_peer_exit')))
        with self.pipes() as wire, self.dispatch_pipes() as auth, self.observation_pipe() as reads:
            host, child = socket.socketpair()
            with host, child:
                self.control = host
                yield (*wire, *auth, reads, child)

    def _lifecycle(self, end, outer, *, exiting):
        owner, ticket = self.owner, self.ticket
        endpoint, held, tid = self.selected
        phase = 'exit' if exiting else 'launch'
        _require(self.lifecycle == ('running' if exiting else 'unused'))
        if exiting:
            _require(self.delete_receipt == 'confirmed')
        expected = json.dumps([phase, self.session if exiting else _CREATE],
                              separators=(',', ':')).encode() + b'\n'
        watched = [outer, held]
        if not exiting:
            watched.extend(self.local)
        pending = [self.control, *watched]
        _require(select.select(pending, [], pending, _remaining(end)) == ([self.control], [], []))
        _require(_recv(self.control, len(expected), end) == expected)
        self.control.setblocking(False)

        @contextmanager
        def current():
            self.check(end)
            with owner.commit(end):
                _require(owner.ticket is ticket and owner.selected is self.selected
                         and owner.state == ('started' if exiting else 'after'))
                _require(select.select(pending, [], pending, 0) == ([], [], []))
                _remaining(end)
                yield

        def sample_pair():
            # Only this fixed service is available outside the instance lifetime.
            # Re-select on a fresh owned stream, never reuse a prior sample.
            with current():
                pass
            with endpoint.measurement(held, end, cleanup=exiting) as (sock, identity):
                def send(target, frame, limit, *, idle=False):
                    target.setblocking(False)
                    with current():
                        identity()
                        sockets = [*pending, target]
                        _require(select.select(sockets, [], sockets, 0) == ([], [], []))
                        from .station_runtime import IssuedTicket
                        if type(ticket) is IssuedTicket:
                            ticket.bootstrap.check(endpoint,held,tid,limit)
                        endpoint.generation.check_live()
                        owner.authority.check_live()
                        _remaining(limit)
                        if idle:
                            ticket.raw.port.drain.claim_idle(limit)
                        _require(target.send(frame) == len(frame))
                _service(sock, 'host:tport:serial:' + self.serial, end, send)
                _require(struct.unpack('=Q', _recv(sock, 8, end))[0] == tid)
                from .station_exchange import _BoundReservation
                from .station_runtime import IssuedTicket
                if type(ticket) is IssuedTicket and type(ticket.raw) is _BoundReservation:
                    _service(sock,role_query(False),end,lambda *args: send(*args,idle=exiting))
                    samples=role_read(sock,end,False)
                    identity()
                    with current():
                        ticket.raw.sample(samples,exiting,end)
                else:
                    _service(sock, _PAIR, end, send)
                    _confirmed_match(sock, end)
                    identity()

        if not exiting:
            sample_pair()
            from .station_exchange import _BoundReservation
            from .station_runtime import IssuedTicket
            if type(ticket) is IssuedTicket and type(ticket.raw) is _BoundReservation:
                from .carrier import RunnerInstance
                port=ticket.raw.port
                _require(port.peer is None and port.ticket is ticket)
                port.peer=RunnerInstance(port,end)
        with current():
            if not exiting:
                # Only initiate under the send lock. Await independent evidence
                # outside it. A lost acknowledgement never retries the launch.
                self.lifecycle = 'launch_pending'
                handle = ticket.launch_peer(endpoint, tid, owner.key, end)
                _require(handle is not None and type(handle) not in (bool, int, str, bytes))
            else:
                self.lifecycle = 'exit_pending'
        if exiting:
            # Neither the child nor this request supplies the expected IDs.
            handle, generation, sid = ticket.observe_peer_exit(end)
            _require(handle is self.instance and type(generation) is str and generation == self.generation
                     and type(sid) is str and sid == self.session)
            sample_pair()
        else:
            self.instance, self.generation, digest = ticket.peer_instance(endpoint, tid, owner.key, end)
            _require(self.instance is handle and type(self.generation) is str and self.generation.strip()
                     and type(digest) is str and digest == _CREATE)
        with current():
            if not exiting:
                _require(ticket.owns_peer(handle, self.generation, endpoint, tid, None, end) is True)
            answer = json.dumps([phase, True], separators=(',', ':')).encode() + b'\n'
            _require(select.select(pending, [], pending, 0) == ([], [], []))
            _remaining(end)
            _require(self.control.send(answer) == len(answer))
            self.lifecycle = 'exited' if exiting else 'running'

    @contextmanager
    def pipes(self):
        _require(self.phase == 'unused' and threading.get_ident() == self.thread)
        self.phase = 'uncertain'
        with ExitStack() as stack:
            pairs = []
            for _ in range(2):
                local, child = socket.socketpair()
                pairs.append((stack.enter_context(local), stack.enter_context(child)))
            self.local = [pair[0] for pair in pairs]
            self.phase = 'ready'
            try:
                yield tuple(pair[1] for pair in pairs)
            finally:
                if self.phase != 'deleted':
                    self.phase = 'uncertain'

    @contextmanager
    def dispatch_pipes(self):
        """Child ends for the outer router only. Never expose them in a profile."""
        _require(self.phase == 'ready' and self.dispatch is None and threading.get_ident() == self.thread)
        with ExitStack() as stack:
            pairs = []
            for _ in range(2):
                parent, child = socket.socketpair()
                pairs.append((stack.enter_context(parent), stack.enter_context(child)))
                parent.setblocking(False)
            self.dispatch = [p[0] for p in pairs]
            yield tuple(p[1] for p in pairs)

    @contextmanager
    def observation_pipe(self):
        from .peer_observation import Observations
        _require(self.phase == 'ready' and self.observations is None and threading.get_ident() == self.thread)
        host, child = socket.socketpair()
        with host, child:
            self.observations = Observations(self, host)
            yield child

    def before_outer(self, deleting):
        _require(threading.get_ident() == self.thread and
                 self.phase == ('opened' if deleting else 'ready') and self.dispatch is not None)
        watch = [self.local[int(deleting)], self.dispatch[int(deleting)]]
        if self.control is not None:
            watch.append(self.control)
        _require(select.select(watch, [], watch, 0) == ([], [], []))

    def dispatched(self, conn, method, route, nonce, end):
        # Called under the same send commit, only after a complete outer send.
        # A copied HTTP request on another connection cannot spend this record.
        deleting = method == 'DELETE'
        self.before_outer(deleting)
        source, dest = conn.getsockname(), conn.getpeername()
        _require(source[0] == dest[0] == '127.0.0.1')
        token = json.dumps([method, route, nonce, source[1], dest[1]], separators=(',', ':')).encode()
        pipe = self.dispatch[int(deleting)]
        _require(len(token) <= 1024)
        _remaining(min(end, self.end))
        _require(pipe.send(token) == len(token))
        pipe.shutdown(socket.SHUT_WR)

    def exchange(self, deadline, *, outer=None):
        _require(threading.get_ident() == self.thread and self.phase in ('ready', 'opened'))
        deleting = self.phase == 'opened'
        self.phase = 'uncertain'  # never replay even on a lost local reply
        _require(type(deadline) in (float, int) and math.isfinite(deadline))
        end = min(self.end, deadline)
        local = self.local[int(deleting)]
        watch = [] if outer is None else [outer]
        if self.control is not None:
            _require(outer is not None)
            if not deleting:
                self._lifecycle(end, outer, exiting=False)
            watch.append(self.control)
        if outer is not None:
            # An early outer reply (even 200), hangup or simultaneous readiness
            # is not a request to perform the inner operation.
            waiting = [local, *watch]
            _require(select.select(waiting, [], waiting, _remaining(end)) == ([local], [], []))
        first, fields, body = _frame(local, end)
        expected = (b'DELETE /session/' + self.session.encode() if deleting else b'POST /session')
        _require(first == expected + b' HTTP/1.1' and bool(body) != deleting)
        _require(fields == {b'host': b'127.0.0.1', b'connection': b'close',
                            b'content-type': b'application/json', b'content-length': str(len(body)).encode()})
        # Only the fixed route and a body bound by the station may cross.
        wire = _encode(first, body, b'Host: 127.0.0.1\r\n')
        owner, ticket = self.owner, self.ticket
        endpoint, held, tid = self.selected
        self.check(end)
        _require(owner.ticket is ticket and owner.selected is self.selected)
        if not deleting and self.control is not None:
            _require(self.lifecycle == 'running' and hashlib.sha256(body).hexdigest() == _CREATE)
        elif not deleting:
            claim = getattr(ticket, 'peer_instance', None)
            _require(callable(claim) and callable(getattr(ticket, 'owns_peer', None)))
            self.instance, self.generation, digest = claim(endpoint, tid, owner.key, end)
            _require(self.instance is not None and type(digest) is str
                     and type(self.generation) is str and self.generation.strip()
                     and digest == hashlib.sha256(body).hexdigest())

        with self._transport(local, watch, end, 'started' if deleting else 'after',cleanup=deleting) as channel:
            sock, send, identity, commit = channel
            _service(sock, _DEVICE, end, send)
            send(sock, wire, end, http=True)
            sid, answer = _answer(sock, end, deleting, self.session)
            identity()
            from .carrier import RunnerInstance
            if deleting and type(self.instance) is RunnerInstance:
                self.instance.port.drain.confirm_response(self.instance,self.generation,self.session,end)
            reply = _encode(b'HTTP/1.1 200 OK', answer)
        local.setblocking(False)
        if not deleting and type(self.instance) is RunnerInstance:
            self.instance.created(sid,end)
        controlled_delete = deleting and self.control is not None
        if controlled_delete:
            # Only a complete inner 200/null for this session can cause the
            # Observer to notify this Runner. Never wait for the outer reply
            # (or for the Observer under the coordinator's send lock).
            with commit():
                _require(self.lifecycle == 'running' and self.delete_receipt == 'unused')
                self.delete_receipt = 'unknown'
            _require(ticket.confirm_peer_delete(self.instance, self.generation,
                                                self.session, end) is True)
        with commit():
            if controlled_delete:
                self.delete_receipt = 'confirmed'  # not evidence of peer exit
            _require(local.send(reply) == len(reply))
            self.session = self.session if deleting else sid
        if deleting and self.control is not None:
            self._lifecycle(end, outer, exiting=True)
        self.phase = 'deleted' if deleting else 'opened'

    @contextmanager
    def _transport(self, local, watch, end, state, *, cleanup=False, nav_delivery=None):
        owner, ticket = self.owner, self.ticket
        endpoint, held, tid = self.selected
        @contextmanager
        def commit(stream=None):
            self.check(end)
            with owner.commit(end):
                _require(owner.selected is self.selected and owner.ticket is ticket
                         and owner.state == state)
                _require(ticket.owns_peer(self.instance, self.generation, endpoint, tid, stream, end) is True)
                sockets = [held, local] + watch + ([stream] if stream is not None else [])
                _require(select.select(sockets, [], sockets, 0) == ([], [], []))
                _remaining(end)
                yield

        with commit():
            pass
        with endpoint.measurement(held, end, cleanup=cleanup) as (sock, identity):
            def send(target, frame, limit, *, http=False):
                target.setblocking(False)
                with commit(target if http else None):
                    identity()
                    sockets = [held, local, target] + watch
                    _require(select.select(sockets, [], sockets, 0) == ([], [], []))
                    _remaining(limit)
                    from .station_runtime import IssuedTicket
                    if type(ticket) is IssuedTicket:
                        _require(not ticket.bootstrap.retiring)
                        ticket.bootstrap.check(endpoint,held,tid,limit)
                        if ticket._needs_activation:
                            _require(len(ticket.bootstrap.streams)==3)
                        # The final identity read may outlive the Observer.
                        # Recheck its original reader and duplex under commit.
                        from .station_exchange import _BoundReservation
                        if type(ticket.raw) is _BoundReservation:
                            port=ticket.raw.port
                            _require(port.ticket is ticket and port.drain is not None
                                     and port.reader is not None and port.channel is not None)
                            port.drain.guard(limit)
                            ticket.raw.check_carrier(limit)
                    if http:
                        from .carrier import RunnerInstance
                        if cleanup and type(self.instance) is RunnerInstance:
                            self.instance.port.drain.claim_delete(self.instance,self.generation,self.session,limit)
                        self.attempted.append(frame.split(b' ',1)[0].decode())
                        if nav_delivery is not None:nav_delivery['downstream_write']='unknown'
                    _require(target.send(frame) == len(frame))
                    if http and nav_delivery is not None:nav_delivery['downstream_write']='complete'
            _service(sock, 'host:tport:serial:' + self.serial, end, send)
            _require(struct.unpack('=Q', _recv(sock, 8, end))[0] == tid)
            yield sock, send, identity, commit
