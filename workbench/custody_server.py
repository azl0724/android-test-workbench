"""Single-interpreter resource-owner transaction core, not a signing endpoint.

Private issuance uses the existing authenticated deployment dispatch. No
keys, operator identity, caller-specified lease path or transport are accepted
here. Decisions are private: neither a decision nor its digest is a grant.
"""
from contextlib import contextmanager
import json
import os
import threading
import time

from . import station_deployment as deploy
from .guest_baseline import ServiceGeneration


def _check(ok):
    if not ok:
        raise ValueError('custody_decision_unconfirmed')


class _Transaction:
    """One resource attempt. Never recycle a slot, including on timeout."""

    def __init__(self):
        self.lock = threading.Lock()
        self.pid = os.getpid()
        self.stage = 'fresh'
        self.intent = self.lease = self.generation = self.ticket = self.proof = None
        self.stop = threading.Event()

    @contextmanager
    def locked(self, end):
        _check(self.pid == os.getpid() and self.lock.acquire(timeout=deploy._budget(end)))
        try:
            deploy._budget(end)
            yield
        finally:
            self.lock.release()

    def begin(self, intent, lease, end, *, original):
        with self.locked(end):
            _check(self.stage == 'fresh' and not self.stop.is_set())
            _check(type(original) is ServiceGeneration)
            self.generation = original
            self.intent, self.lease, self.end = intent, lease, end
            self.stage = 'pending'
        # A second owner object cannot reuse the same live lease. The
        # marker survives a crash and is never treated as a positive receipt.
        with lease.verification_claim('custody:'+lease.verification_key,
                                      deploy._sha(intent), end, time.monotonic):
            lease.check_station()

    @contextmanager
    def decision(self, lease, ticket, end):
        generation = self.generation
        _check(type(generation) is ServiceGeneration)
        with lease._claim_lock(end, time.monotonic), generation.sending(end), self.locked(end):
            _check(self.lease is lease and end == self.end and ticket.generation is generation and
                   generation is self.generation)
            lease.check_station()
            yield generation

    def commit(self, op, intent, lease, proof, ticket, generation, end):
        # Caller holds live lease, service generation and the decision lock.
        _check(ticket.generation is generation and self.generation is generation)
        generation.check_live()
        _check(intent is self.intent and lease is self.lease and not self.stop.is_set()
               and lease.acquired and not lease.finished and time.monotonic() < end)
        if op == 'issue':
            _check(self.stage == 'pending' and ticket is not None)
            self.proof, self.ticket = proof, ticket
            self.stage = 'reserved'
        else:
            _check((op, self.stage) in (('redeem', 'reserved'), ('deliver', 'consuming'))
                   and self.proof is proof and self.ticket is ticket)
            # A lost issuer response leaves consuming spent, never deliverable
            # by retry. Only the native caller observes the independent ack.
            self.stage = 'consuming' if op == 'redeem' else 'redeemed'
        return generation

    def fence(self, intent):
        # Stop admission before waiting for in-flight sends. Expiry or a lost
        # acknowledgement never restores eligibility.
        _check(self.pid == os.getpid() and (self.intent is None or self.intent is intent))
        self.stop.set()
        if self.generation is not None:
            self.generation.revoke_until(time.monotonic())

    def cancel(self, intent, end):
        self.fence(intent)
        if self.generation is not None:
            _check(self.generation.revoke_until(end))
        with self.locked(end):
            _check(self.stage in ('fresh', 'pending', 'reserved', 'consuming', 'redeemed'))
            self.stage = 'cancelled'
            self.ticket = self.proof = None


class CustodyServer:
    """Local half of the enrolled authority. Construct once per reservation.

    The independent owner retains its dormant object and signing capability.
    A cross-process peer must never deserialize a PyObject or lease descriptor.
    """

    def __init__(self):
        self._tx = _Transaction()

    def _decide(self, step, intent, proof, ticket, end):
        op = 'redeem' if step == 'deliver' else step
        frame = getattr(deploy._dispatch, 'current', None)
        _check(frame is not None and frame[0] == op and frame[2] is intent
               and frame[3] == end and type(intent) is bytes and len(intent) <= 16384)
        lease, plan = frame[1], frame[4]
        original = ticket.generation if step == 'issue' else self._tx.generation
        _check(type(original) is ServiceGeneration)
        _check(type(plan) is deploy._Deployment and plan.pid == os.getpid()
               and plan.reservation.owner is plan)
        claim = json.loads(intent)
        _check(type(claim) is list and len(claim) == 18 and type(claim[16]) is int
               and claim[16] >= int(end*1e9))
        with lease._claim_lock(end, time.monotonic):
            expected = [*deploy._INTENT, plan.pin[1], plan.resource, plan.grant,
                        plan.command, plan.intent, plan.pid, lease.verification_key,
                        plan.nonce, int(end*1e9), claim[16],
                        ['workbench.held-lease/1', *lease.bind_station()]]
            _check(intent == deploy._encode(expected))
        if op == 'issue':
            self._tx.begin(intent, lease, end, original=original)
        # A signature is independently checked here even when the caller
        # will also check it. No crypto or external I/O under the state lock.
        enrollment = deploy._enrollment(end)
        # BuiltinImporter can reconstruct a module wrapper. The immutable
        # enrollment and release generation (not that wrapper) are checked
        # inside _check_dispatch at every transition.
        deploy._verify(enrollment[2], intent, proof, lambda: deploy._budget(end))
        with self._tx.decision(lease, ticket, end) as generation:
            with deploy._check_dispatch(op, intent, end, claim, enrollment[:7]):
                return self._tx.commit(step, intent, lease, proof, ticket, generation, end)

    def reserve(self, intent, proof, ticket, end):
        self._decide('issue', intent, proof, ticket, end)

    def redeem(self, intent, proof, ticket, end):
        self._decide('redeem', intent, proof, ticket, end)

    def deliver(self, intent, proof, ticket, end):
        return self._decide('deliver', intent, proof, ticket, end)

    def fence(self, intent):
        self._tx.fence(intent)

    def cancel(self, intent, end):
        self._tx.cancel(intent, end)
