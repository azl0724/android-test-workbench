"""Offline ResponseModel and consumable queue controls. No daemon."""
import json
import socket
import time
import unittest
from unittest.mock import Mock

from workbench.peer_bridge import _answer, _encode
from workbench.peer_observation import _uia, TARGET
from workbench.sealed_listener import SealedListener
from workbench.ui_elements import ELEMENT, FIELDS

SID = 'uia2-7'
CAPS = {'firstMatch': [{'platformName': 'Android'}], 'alwaysMatch': {}}
ROW = {ELEMENT: 'item', **{'attribute/'+f: None for f in FIELDS},
       'attribute/package': TARGET, 'attribute/displayed': True}
VALUES = {'create': {'sessionId': SID, 'capabilities': CAPS}, 'settings': None,
          'inventory': [ROW], 'tap:item': None, 'back': None, 'delete': None}


class WireTests(unittest.TestCase):
    def exchange(self, op, body, short=False):
        client, peer = socket.socketpair()
        end = time.monotonic()+1
        with client, peer:
            frame = _encode(b'HTTP/1.1 200 OK', body)
            if op not in ('create', 'delete'):
                peer.sendall(b'OKAY')
            peer.sendall(frame[:-1] if short else frame)
            peer.shutdown(socket.SHUT_WR)
            if op in ('create', 'delete'):
                return _answer(client, end, op=='delete', SID if op=='delete' else None)
            return _uia(client, Mock(), end, SID, op, self.delivery)

    def test_six_envelopes(self):
        for op, value in VALUES.items():
            with self.subTest(op=op):
                self.delivery = {}
                result = self.exchange(op, json.dumps(dict(sessionId=SID, value=value)).encode())
                if op == 'create':
                    self.assertEqual(result, (SID, b'{"value":{"sessionId":"uia2-7"}}'))
                elif op == 'delete':
                    self.assertEqual(result, (None, b'{"value":null}'))
                else:
                    self.assertEqual(result, value)
                    self.assertEqual(bool(self.delivery.get('inner_acknowledged')), op in ('tap:item','back'))

    def test_wrong_session_incomplete_or_extra_evidence(self):
        for op, value in VALUES.items():
            good = dict(sessionId=SID, value=value)
            for obj in (dict(value=value), dict(sessionId=SID), dict(good, sessionId='other'),
                        dict(good, ts=1), good):
                with self.subTest(op=op, keys=list(obj), short=obj is good):
                    self.delivery = {}
                    with self.assertRaises(ValueError):
                        self.exchange(op, json.dumps(obj).encode(), obj is good)
                    self.assertNotIn('inner_acknowledged', self.delivery)
        for body in (b'{"sessionId":"uia2-7","value":{"sessionId":"uia2-7"}}',
                     b'{"sessionId":"uia2-7","value":null,"value":null}'):
            with self.assertRaises(ValueError):
                self.exchange('create', body)

    def test_bounded_chain(self):
        for capacity, extra, completed in ((34,1,26), (38,1,27), (38,4,27), (38,5,26), (39,5,27), (39,6,26)):
            pool = SealedListener()
            pool.listener = Mock()
            pool.listener.fileno.return_value = 1
            pool.clients = list(range(capacity))
            for _ in range(5+extra):
                pool.take()
            for _ in range(completed):
                pool.take()
            if completed < 27:
                with self.assertRaisesRegex(ValueError, 'owned_adb_pool_exhausted'):
                    pool.take()
            if capacity == 39 and extra == 5:
                self.assertEqual(capacity, pool.CAPACITY)
                with self.assertRaisesRegex(ValueError, 'owned_adb_pool_exhausted'):
                    pool.take()
                self.assertEqual([pool.take(cleanup=True) for _ in range(2)], [37,38])
                with self.assertRaisesRegex(ValueError, 'owned_adb_pool_exhausted'):
                    pool.take(cleanup=True)
