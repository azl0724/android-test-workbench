"""One publication per phase from the pinned router, never from the HTTP client."""
from contextlib import ExitStack
import json
import os
import re

from .guest_baseline import _remaining
from .helper_terminal import START_LENGTH


def _require(ok):
    if not ok:
        raise ValueError('driver_router_unverified')


class RouterWitness:
    def __init__(self, stack, bridge):
        self.bridge = bridge
        self.readers = {}
        self.start = None
        self.writers = stack.enter_context(ExitStack())
        writes = []
        for op in ('started', 'terminal'):
            read, write = os.pipe()
            self.writers.callback(os.close, write)
            stack.callback(os.close, read)
            os.set_blocking(read, False)
            self.readers[op] = read
            writes.append(write)
        self.fds = tuple(writes)

    def collect(self, op, end):
        # The child must publish and close before completing the HTTP response.
        # No waiting, retries, or interpreting a prefix as a receipt.
        _remaining(end)
        reader = self.readers.pop(op)
        raw = os.read(reader, 513)
        _require(0 < len(raw) <= 512 and os.read(reader, 1) == b'')
        frame = json.loads(raw)
        _require(type(frame) is list and len(frame) == 5)
        verb, nonce, port, outer, inner = frame
        opening = op == 'started'
        b = self.bridge
        _require(verb == ('POST' if opening else 'DELETE')
                 and b.phase == ('opened' if opening else 'deleted')
                 and type(nonce) is str and re.fullmatch('[a-f0-9]{32}', nonce)
                 and type(port) is int and 0 < port <= 65535
                 and type(outer) is str and re.fullmatch('[a-zA-Z0-9_-]{1,128}', outer)
                 and type(inner) is str and inner == b.session)
        owner = b.owner
        endpoint, _, tid = b.selected
        generation = b.generation
        binding = [owner.key, f'http://127.0.0.1:{port}', '/session/' + outer]
        identity = (binding, inner, generation, tid)
        _require(owner.ticket is b.ticket and owner.selected is b.selected)
        if opening:
            _require(self.start is None)
        else:
            _require(self.start is not None and self.start[0] == identity
                     and self.start[1] != nonce and b.outer_session == binding[2])

        # No host identifiers are sent to the station. The exact instance and
        # endpoint are capabilities, not numbers or serialized profile values.
        _remaining(end)
        obs = b.ticket.observe_android(op, end)
        _remaining(end)
        _require(type(obs) is dict and obs.get('instance') is b.instance and b.instance is not None
                 and obs.get('endpoint') is endpoint and obs.get('lease') == owner.key
                 and type(obs.get('transport')) is int and obs['transport'] == tid
                 and obs.get('generation') == generation and obs.get('session') == inner)
        events = obs.get('events')
        _require(type(events) is list)
        if opening:
            self.start = identity, nonce
        else:
            _require(events[START_LENGTH:START_LENGTH+1] == [['peer_delete', generation]])
            events = [*events[:START_LENGTH], ['cleanup_dispatch', binding[2], nonce],
                      ['peer_delete', generation, nonce], *events[START_LENGTH+1:]]
        # SessionWitness separately verifies the HTTP exchange, ordered Android
        # events, both helper terminals, and equality with the start prefix.
        return dict(binding=binding, generation=generation, events=events,
                    creation_nonce=self.start[1])
