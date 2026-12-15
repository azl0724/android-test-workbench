"""Review-only current handoff assessment. Not linked into either launcher.

The resource owner must already hold an exclusive, authenticated admission
fence across ALL session and forwarding issuers for the original selection.
There is intentionally no CLI, file importer, connection or state writer.
An assessment is not a capability and can never be replayed for admission.
"""
import base64
from dataclasses import dataclass
import hashlib
import json
import math
import os
import re
import secrets
import time

from workbench.device_lease import LeaseBlocked
from workbench.guest_baseline import _remaining, ServiceGeneration
from workbench.helper_admission import PACKAGES
from workbench.lease_recovery import _locked_original, stamp
from workbench.peer_bridge import _OBSERVER, _UID_READ, _idle_reply


ROLES = (*PACKAGES, _OBSERVER)
# No requirement to know an old PID. Each package must map uniquely to
# a different, independently measured UID for Android user zero.
QUERY = ("shell,v2,raw:user=$(am get-current-user) && [ \"$user\" = 0 ] || exit 51\n"
         + _UID_READ.format(packages=" ".join(ROLES))).encode("ascii")


def _require(ok):
    if not ok:
        raise LeaseBlocked("current_baseline_unverified")


@dataclass(frozen=True)
class Binding:
    resource: str
    deployment: str
    transport: int
    epoch: int  # changes on any admission, not just on process restart
    uids: tuple
    sessions: tuple  # independently pinned owner instance digests
    forwards: tuple


def _validate(bound, key):
    _require(type(bound) is Binding and bound.resource == key)
    for number in (bound.transport, bound.epoch):
        _require(type(number) is int and 0 < number < 2**64)
    _require(type(bound.uids) is tuple and len(bound.uids) == len(ROLES)
             and all(type(uid) is int and 10000 <= uid < 20000 for uid in bound.uids)
             and len(set(bound.uids)) == len(ROLES))
    for group in (bound.sessions, bound.forwards, (bound.deployment,)):
        _require(type(group) is tuple and 0 < len(group) <= 16
                 and all(type(x) is str and re.fullmatch('[0-9a-f]{64}', x) for x in group)
                 and len(set(group)) == len(group))


def _empty(observed, expected, challenge, kind):
    # A missing owner is not an empty inventory. Even one unattributed
    # instance prevents the handoff. Never issue a cleanup based on this.
    _require(type(observed) is tuple and len(observed)==3
             and observed[:2]==(challenge,kind))
    observed=observed[2]
    _require(type(observed) is dict and observed.keys() == set(expected)
             and all(type(items) is tuple and not items for items in observed.values()))


def _sample(owner, bound, generation, challenge, stable, end):
    def current():
        _remaining(end)
        stable()
        actual = owner.current(challenge, end)
        _validate(actual, bound.resource)
        _require(actual == bound and owner.generation is generation)
        generation.check_live()
        stable()
        _remaining(end)

    current()
    # The fixed reader owns the transport and must call current immediately
    # before sending. The returned stream starts at the first shell-v2 frame.
    # An external __exit__ may suppress a failed read. Each round needs
    # its own evidence of normal body completion, not just context exit.
    read_complete = False
    with owner.read_idle(QUERY, challenge, current, end) as stream:
        ids = _idle_reply(stream, end, ROLES)
        _require(tuple(map(int, ids)) == bound.uids)
        read_complete = True
    _require(read_complete)
    current()
    sessions=owner.sessions(challenge, end)
    _empty(sessions, bound.sessions, challenge, 'sessions')
    session_set=sorted(sessions[2])
    current()
    forwards=owner.forwards(challenge, end)
    _empty(forwards, bound.forwards, challenge, 'forwards')
    forward_set=sorted(forwards[2])
    current()
    return current, dict(round=challenge[1],idle_uids=list(map(int,ids)),
                         empty_sessions=session_set,empty_forwards=forward_set)


def _reread(directory,opened,name,expected,original,end):
    _remaining(end)
    fd=opened(name,os.O_RDONLY,dir_fd=directory)
    info=os.fstat(fd)
    _require(info.st_nlink==1 and stamp(info)==original and info.st_size==len(expected))
    _remaining(end)
    _require(os.pread(fd,len(expected)+1,0)==expected)
    _remaining(end)
    _require(stamp(os.stat(name,dir_fd=directory,follow_symlinks=False))==original)
    _remaining(end)


def assess(lease, expected, owner, deadline):
    """Single attempt, no repair, no durable clean marker. Owner calls must
    honor the same absolute deadline. Only accept a continuously held fence.
    """
    _require(type(deadline) in (float, int) and math.isfinite(deadline))
    end = min(deadline, time.monotonic() + 10)
    _remaining(end)
    # The deployment/selection side, not the sampling peer, supplies the
    # expected authority set. This code validates consistency, not provenance.
    _validate(expected,lease.key)
    with _locked_original(lease) as (directory, opened, stable, lock, before, raw):
        nonce = secrets.token_hex(32)
        old = hashlib.sha256(raw).hexdigest()
        identity = (lease.key, stamp(os.fstat(lock)), stamp(before), old, nonce,
                    hashlib.sha256(json.dumps(vars(expected),sort_keys=True).encode()).hexdigest(),
                    int(end*1e9))
        audit = lease.key + '.baseline.' + nonce
        record = dict(schema='current-baseline-review/1', original=old,
                      original_b64=base64.b64encode(raw).decode('ascii'),
                      historical_terminal='unknown', decision='quarantine_retained',
                      attempt=nonce, lock=identity[1], state=identity[2])
        _remaining(end)
        assessment_complete = False
        with owner.exclude(identity, end) as bound:
            _validate(bound, lease.key)
            _require(bound == expected)
            generation = owner.generation
            _require(type(generation) is ServiceGeneration)
            rounds=[]
            for index in (1, 2):
                current, result = _sample(owner, bound, generation, (identity, index), stable, end)
                rounds.append(result)
            # Persist observations only. If fsync, the final fence check or
            # teardown fails, on-disk bytes alone cannot signal success.
            record.update(samples=2,binding=identity[5],rounds=rounds,
                          deployment=bound.deployment,transport=bound.transport,
                          epoch=bound.epoch,query=hashlib.sha256(QUERY).hexdigest(),
                          deadline_ns=identity[6])
            current()
            fd = opened(audit, os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                        mode=0o600, dir_fd=directory)
            data = (json.dumps(record) + '\n').encode()
            _require(os.write(fd, data) == len(data))
            os.fsync(fd)
            os.fsync(directory)
            current()
            original=stamp(os.fstat(fd))
            _reread(directory,opened,audit,data,original,end)
            current()
            with generation.sending(end):
                info=os.fstat(fd)
                _require(info.st_nlink==1 and info.st_size==len(data)
                         and os.path.samestat(info,os.stat(
                             audit,dir_fd=directory,follow_symlinks=False)))
                stable()
                generation.check_live()
                _remaining(end)
            assessment_complete = True
        # Suppression of an inventory, audit or final-fence error by the
        # owner cannot turn partial evidence into a successful observation.
        _require(assessment_complete)
        stable()
        # A completed observation survives independent reopen. It is not
        # a lease commit, a claim about old teardown, or future admission.
        _reread(directory,opened,audit,data,original,end)
        _remaining(end)
        return 'current_idle_observed_quarantine_retained'
