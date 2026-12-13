"""Separate anonymous child receipts and station observations, no devices."""
from contextlib import ExitStack
import json
import os
from types import SimpleNamespace
import time
import unittest

from helper_terminal_fixture import owned_end
from workbench.helper_terminal import SessionWitness
from workbench.router_witness import RouterWitness


class RouterTests(unittest.TestCase):
    def case(self, mode):
        stack = self.enterContext(ExitStack())
        endpoint, handle = object(), object()
        selected = endpoint, None, 7
        observations = []

        def observe(op, deadline):
            observations.append(op)
            events = owned_end(None, None, None)['events']
            if op == 'started':
                events = events[:6]
            else:
                events[6:8] = [['peer_delete', 'G']]
                if mode == 'no-exit':
                    del events[7]
            return dict(lease='fixture-lease', endpoint=endpoint, transport=7,
                        instance=handle, generation='G', events=events,
                        session='other' if mode == 'wrong-guest' else 'inner')

        ticket = SimpleNamespace(observe_android=observe)
        owner = SimpleNamespace(ticket=ticket, selected=selected, key='fixture-lease')
        b = SimpleNamespace(phase='opened', session='inner', owner=owner, selected=selected,
                            generation='G', instance=handle, ticket=ticket)
        router = RouterWitness(stack, b)
        first, second = router.fds
        post = ['POST', 'a'*32, 8754, 'outer', 'inner']
        delete = ['DELETE', 'b'*32, 8754, 'outer', 'inner']
        if mode == 'wrong-host':
            post[-1] = 'other'
        if mode == 'replay':
            delete = post
        if mode == 'missing':
            return_data = b''
        else:
            return_data = json.dumps(post).encode()
        os.write(first, return_data)
        os.write(second, json.dumps(delete).encode())
        router.writers.close()

        def exchange(op, fields, end):
            self.assertEqual(fields, {})
            return router.collect(op, end)

        end = time.monotonic()+3
        witness = SessionWitness(owner.key, SimpleNamespace(exchange=exchange), lambda _: None, end)
        witness.bridge = b
        runtime = SimpleNamespace(url='http://127.0.0.1:8754')
        path = '/session/outer'
        if mode in ('missing','wrong-guest','wrong-host'):
            with self.assertRaisesRegex(ValueError,'driver_router_unverified'):
                witness.started(runtime, path, 'a'*32, end)
            self.assertEqual(observations, ['started'] if mode=='wrong-guest' else [])
            return
        witness.started(runtime, path, 'a'*32, end)
        b.phase = 'deleted'
        args = runtime, path, (path, 'b'*32, 'http-2', 200), end
        if mode=='healthy':
            self.assertEqual(witness(*args)['generation'],'G')
        else:
            with self.assertRaisesRegex(ValueError,'driver_(router|helper_terminal)_unverified'):
                witness(*args)
        with self.assertRaises(ValueError):
            witness(*args)
        self.assertEqual(observations,['started'] if mode=='replay' else ['started','terminal'])

    def test_join(self):
        for mode in ('healthy','missing','wrong-guest','wrong-host','replay','no-exit'):
            with self.subTest(mode=mode):
                self.case(mode)
