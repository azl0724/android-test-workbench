"""Explicit operator-once software profile. No signing RPC, no key material."""
import json
from contextlib import contextmanager
import os
from pathlib import Path
import re
import secrets
import select
import time

from . import software_boot as sw, station_deployment as dep
from .deployment_identity import require, _stamp
from .device_lease import DeviceLease, operator_root

PREFIX = sw.PREFIX + 'operator-once:'
FIRST_PREFIX = PREFIX + 'initial:'
WINDOW = 90_000_000_000


def first_grant(grant):
    return type(grant) is str and re.fullmatch(re.escape(FIRST_PREFIX)+'[0-9a-f]{64}',grant) is not None


def selected(grant):
    if first_grant(grant):
        return True
    if not grant.startswith(PREFIX):
        return False
    require(re.fullmatch(re.escape(PREFIX) + '[0-9a-f]{64}', grant))
    return True


def _private(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(fd)
        DeviceLease.private(info)
        data = stream.read(limit + 1)
        require(0 < len(data) == info.st_size <= limit and os.path.samestat(info, path.lstat()))
        return data


def source(config, journal, receipt, *, initial=False):
    # A previous observation selects a *candidate*, not a live device.
    from .reader_config import PACKAGE, load
    from .component_journal import interpret
    from .owned_adb import _canonical_target
    serial = _canonical_target(load(config, PACKAGE)[0]['serial'])
    raw, wire = _private(journal, 16384), _private(receipt, 4096)
    result = interpret(raw, wire)
    require(result.get('status') == 'observed' and result['send_phase'] == 'confirmed')
    key = dep._sha(serial.encode('ascii'))
    observation = json.loads(raw.splitlines()[0])['observation']
    require(observation['resource_key'] == key and
            observation['current']['workbench_flock'] == 'exclusion_confirmed')
    component = result['fields']['launcher_component']
    digest = dep._sha(dep._encode(['workbench.operator-source/1', key, component,
                                  dep._sha(raw), dep._sha(wire)]))
    return key, component, (FIRST_PREFIX if initial else PREFIX) + digest


def _path(identity):
    root = operator_root()
    DeviceLease.private(root.lstat(), directory=True)
    require(root.resolve(strict=True) == root)
    return root / ('local-current-' + identity.digest)


def _publish(path, raw):
    # Exclusive even on partial failure. Never overwrite a prior decision.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _scope(final, resource, grant, intent):
    require(selected(grant))
    return ['workbench.operator-once/1', os.getuid(), final.digest, final.epoch,
            list(final.policy), resource, grant, intent, 'run', 60,
            *([6,[1,0,0]] if first_grant(grant) else [27,[2,1,1]])]


def _confirm(profile, final, intent):
    from . import _mac_attended as native
    console = native.console_session()
    require(type(console) is int and console >= 0 and os.getuid() == os.geteuid())
    challenge = secrets.token_hex(6)
    details = [profile[k] for k in ('package','serial','activity','home_anchor','navigation','system_port')]
    scope = ('One run, exact wireless peer, 60s/6, foreground inventory only; no navigation or Back, cleanup.\n'
             if first_grant(profile['authorization_ref']) else
             'One run, exact wireless peer, 60s/27, one navigation and Back, cleanup.\n')
    message = ('Private local software test; confirm original selection and current deployment.\n' + scope
               + json.dumps(details,ensure_ascii=True) + '\nEpoch ' + str(final.epoch) +
               ' deployment ' + final.digest + '\nIntent ' + intent + '\nType ' + challenge + ': ')
    with open('/dev/tty','r+b',buffering=0) as tty:
        require(tty.isatty() and os.tcgetpgrp(tty.fileno()) == os.getpgrp())
        raw = message.encode('ascii')
        require(tty.write(raw) == len(raw) and select.select([tty],[],[],30)[0])
        require(tty.readline(32) == challenge.encode() + b'\n' and
                os.tcgetpgrp(tty.fileno()) == os.getpgrp() and native.console_session() == console)


def inputs(binding, profile_file, task_file):
    from .driver_entry import load_scope
    from .driver_session import once_intent
    from .reader_config import PACKAGE
    key, component, grant = binding
    profile, limits = load_scope(PACKAGE, profile_file, task_file)
    activity = component.split('/',1)[1]
    require(profile['authorization_ref'] == grant and dep._sha(profile['serial'].encode()) == key
            and profile['activity'] in (activity, PACKAGE+activity if activity.startswith('.') else activity))
    profile['_invocation'] = dict(command='run', repeats=1, issue=dep._sha(dep._encode(None)),
                                  rules=dep._sha(dep._encode([])), limits=limits,
                                  exploration=[1,0,0] if first_grant(grant) else [2,1,1])
    intent = once_intent(profile, limits)
    return profile, intent


def approve(binding, profile_file, task_file):
    if not dep._RELEASE_POLICY:
        raise ValueError('operator_release_policy_missing')
    key, _, grant = binding
    profile, intent = inputs(binding, profile_file, task_file)
    plan = dep.load(profile)
    require(plan.intent == intent and plan.resource == key and plan.grant == grant)
    from .driver_runtime import verify_code, verify_toolchain
    paths = {name:Path(value) for name,value in profile['runtime'].items()}
    verify_code(paths['runtime'],paths['candidate'],paths['node'])
    verify_toolchain(paths['sdk'],paths['java'])
    lease = DeviceLease(profile['serial'],operator_root())
    lease.inspect_prior_state()
    path = _path(plan.final)
    require(not path.exists() and not path.with_suffix('.spent').exists())
    _confirm(profile, plan.final, intent)
    lease.inspect_prior_state()
    require(inputs(binding,profile_file,task_file)[1] == intent)
    end = time.monotonic()+2
    plan.release.commit(end)
    plan.final.current(end)
    now = time.monotonic_ns()
    raw = dep._encode(_scope(plan.final, key, grant, intent) +
                      [time.time_ns(),now,now+WINDOW,secrets.token_hex(32)])
    _publish(path, raw)
    return dep._sha(raw)


class Current:
    """Owner spends one current decision before activating this exact boot."""
    def __init__(self, issuer, lookup, end):
        self.final = issuer.final
        self.path = _path(self.final)
        stamp = _stamp(self.path)
        data = _private(self.path, 4096)
        fields = json.loads(data)
        _, resource, grant, _ = issuer.client
        require(type(fields) is list and dep._encode(fields) == data and
                dep._encode(fields[:-4]) == dep._encode(_scope(self.final, resource, grant, issuer.entry[3])))
        wall = fields[-4]
        start, expires, nonce = fields[-3:]
        require(type(wall) is int and wall <= time.time_ns() < wall+WINDOW
                and type(start) is int and type(expires) is int and expires-start == WINDOW
                and 0 < start <= time.monotonic_ns() < expires
                and type(nonce) is str and re.fullmatch('[0-9a-f]{64}',nonce))
        self.end = min(end,expires/1e9)
        self.wall = wall
        self.nonce = bytes.fromhex(nonce)
        self.stamps = [(self.path,stamp)]
        self.check(end)
        self.digest = dep._sha(data)
        self.keys = tuple(lookup(sw.digest(b'workbench.operator-once/1'+point),point)
                          for point in issuer.roots)
        self.check(end)
        self.used = False

    def check(self,end):
        end = min(self.end,end)
        self.final.current(end)
        require(all(_stamp(path)==stamp for path,stamp in self.stamps))
        require(self.wall <= time.time_ns() < self.wall+WINDOW)
        dep._budget(end)

    def activate(self,boot):
        self.check(boot.end)
        require(boot.state=='inactive' and boot.final is self.final and boot.end<=self.end)
        spent = self.path.with_suffix('.spent')
        _publish(spent,dep._encode([self.digest,boot.id.hex(),os.getpid()]))
        self.stamps.append((spent,_stamp(spent)))
        self.check(boot.end)
        signature = self.keys[0](boot.body,boot.end)
        self.check(boot.end)
        boot.operator = self
        boot.approve(signature)

    def issue(self, issuer, reservation, body, proof, end):
        from .custody_receiver import _claim, _live
        end = min(self.end,end)
        uid, resource, grant, public = issuer.client
        row = _claim(body,json.loads(body)[12],uid,issuer.pin,resource,grant)
        require(row[10:12]==['run',issuer.entry[3]] and row[16]<=int(self.end*1e9))
        commitments = sw.digest(body)+sw.digest(proof)
        expected = sw.prefix(self.final,issuer.activation.id,commitments)
        require(reservation.expected==expected and reservation.commitments==commitments
                and issuer.local is reservation and reservation.point not in issuer.roots)
        dep._verify(public,body,proof,lambda:dep._budget(end))
        def current():
            _live(row,body,end)
            issuer._check(body,end)
            self.check(end)
            require(issuer.lock.acquire(timeout=dep._budget(end)))
            try:
                require(issuer.stage=='redeem' and issuer.body==body)
                dep._budget(end)
            finally:
                issuer.lock.release()
        current()
        require(not self.used)
        self.used = True
        cert = expected + self.nonce + (60000).to_bytes(4,'big') + reservation.point + commitments
        records = bytearray()
        for sign, message in zip(self.keys,(b'WBA2'+cert[4:],cert),strict=True):
            current()
            signature = sign(message,end)
            current()
            require(8<=len(signature)<=72)
            records.extend(message+bytes([len(signature)])+signature)
        return bytes(records)


class Transfer:
    """Only after authenticated redemption, ready and original operator presence."""
    def __init__(self, coordinator, serial, end):
        from .owned_adb import review_outbound_policy
        from .station_deployment import _Deployment
        from .station_runtime import IssuedTicket
        from .station_exchange import _BoundReservation
        plan = coordinator.plan.station
        ticket = coordinator.ticket
        require(type(plan) is _Deployment and selected(plan.grant)
                and type(ticket) is IssuedTicket and type(ticket.raw) is _BoundReservation
                and ticket.raw.plan is plan and ticket._needs_activation)
        self.plan,self.owner,self.ticket = plan,coordinator,ticket
        self.policy = review_outbound_policy(serial,plan.resource).encode('ascii')
        self.spent = False
        self.current(coordinator.lease,end)

    def current(self,lease,end):
        c,t,p = self.owner,self.ticket,self.plan
        c.stable()
        require(c.lease is lease and c.state=='ready' and c.ticket is t
                and c.authority is t.generation is t.raw.origin and t.armed
                and t.raw.admitted and t.phase=='new' and t.key==lease.verification_key
                and t.resource==lease.key==p.resource and p.issued.locked()
                and t.raw.key==t.key and t.raw.plan is p and t.raw.generation is c.authority
                and t.identity==['workbench.held-lease/1',*lease.bind_station()])
        p.release.commit(end)
        p.final.current(end)
        t.check_delivery(end)

    @contextmanager
    def launch(self,lease,path,end):
        with self.ticket.generation.sending(end):
            require(not self.spent and _private(path,1024)==self.policy)
            self.spent=True
            self.current(lease,end)
            with self.plan.reservation.decision:
                require(not self.plan.reservation.cancelled and
                        not hasattr(self.ticket.raw,'operator_child_spent'))
                self.ticket.raw.operator_child_spent = True
                self.ticket.generation.check_live()
                dep._budget(end)
                yield
