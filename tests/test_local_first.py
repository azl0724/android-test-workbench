"""No server, device, signing, or simulated terminal receipt."""
from contextlib import ExitStack
from pathlib import Path
import socket
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from workbench.device_lease import DeviceLease, LeaseBlocked
from workbench.driver_session import FIRST_SCOPE, FIRST_OPERATIONS, once_intent, session_inputs
from workbench.local_first import LocalFirstSession, _idle
from workbench.local_operator import FIRST_PREFIX
from workbench.ui_elements import fingerprint


class LocalFirstTests(unittest.TestCase):
    def setUp(self):
        self.stack = self.enterContext(ExitStack())
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.stack.enter_context(patch('workbench.device_lease.operator_root',return_value=root))
        lease = self.stack.enter_context(DeviceLease('synthetic',root))
        with socket.socket() as port:
            port.bind(('127.0.0.1',0))
            self.port = port.getsockname()[1]
        self.limits = dict(max_seconds=60,max_actions=6)
        self.profile = dict(schema='android-ui-device/1',package='com.pengyou.cloneapp',
            data_scope='read_only',operation_scope=FIRST_SCOPE,serial='synthetic',activity='.Main',
            authorization_ref=FIRST_PREFIX+'b'*64,system_port=self.port,_initial_only=True,
            runtime={key:str(root) for key in ('runtime','candidate','node','sdk','java')},
            navigation=[],home_anchor=[],allowed_operations=list(FIRST_OPERATIONS),
            _invocation=dict(command='run',repeats=1,issue=fingerprint(None),rules=fingerprint([]),
                             limits=self.limits,exploration=[1,0,0]))
        self.end = time.monotonic()+60
        self.first = LocalFirstSession(self.profile,self.limits,lease,
                                       once_intent(self.profile,self.limits),self.end)
        self.http = SimpleNamespace(used=0,limit=6,lifecycle_end=self.end,accepted_peer=Mock(),
            resource_guard=Mock(),peer_bridge=object(),request=Mock(return_value={'value':{'sessionId':'one'}}))
        self.caps = session_inputs(self.profile,self.limits)[2]

    def reserve(self):
        self.idle = self.stack.enter_context(patch('workbench.local_first._idle'))
        self.stack.enter_context(self.first.reserve())

    def test_port_held_not_listening_and_contending_lease(self):
        self.reserve()
        self.assertEqual(self.first.reservation.getsockname(),('127.0.0.1',self.port))
        with socket.socket() as other, self.assertRaises(OSError):
            other.bind(('127.0.0.1',self.port))
        with self.assertRaisesRegex(LeaseBlocked,'device_busy'):
            with DeviceLease('synthetic',self.first.lease.directory):self.fail()
        self.idle.side_effect=ValueError('local_listener_busy_or_unknown')
        with self.assertRaisesRegex(ValueError,'busy'):
            self.first.create(self.http,self.caps)
        self.http.request.assert_not_called()

    def test_unknown_or_occupied_not_idle(self):
        for code,out,err in [(0,b'p1\n',b''),(1,b'',b'partial'),(2,b'',b''),(0,b'',b'')]:
            with patch('workbench.local_first.subprocess.run',
                       return_value=subprocess.CompletedProcess([],code,out,err)),self.assertRaises(ValueError):
                _idle(self.port,self.end)

    def test_wrong_intent_and_budget(self):
        self.reserve()
        self.http.lifecycle_end += 1
        with self.assertRaises(ValueError):self.first.create(self.http,self.caps)
        self.http.lifecycle_end = self.end
        self.profile['serial']='other'
        with self.assertRaises(ValueError):self.first.create(self.http,self.caps)
        self.http.request.assert_not_called()

    def test_dispatch_scope_and_unknown_delete(self):
        self.reserve()
        self.first.create(self.http,self.caps)
        self.http.used=1
        for suffix in ('/back','/source','/screenshot','/elements'):
            with self.assertRaises(ValueError):
                self.first.authorize(self.http,'GET','/session/one'+suffix,b'','observation',False)
        with self.assertRaises(ValueError):self.first.delete(self.http,'/session/other')
        self.http.request.side_effect=TimeoutError()
        with self.assertRaises(TimeoutError):self.first.delete(self.http,'/session/one')
        with self.assertRaises(ValueError):self.first.delete(self.http,'/session/one')
        self.assertEqual([c.args[0] for c in self.http.request.call_args_list],['POST','DELETE'])
        self.assertNotEqual(self.first.phase,'delete_received')

    def test_unknown_create_is_never_repeated(self):
        self.reserve()
        self.http.request.side_effect=TimeoutError()
        with self.assertRaises(TimeoutError):self.first.create(self.http,self.caps)
        with self.assertRaises(ValueError):self.first.create(self.http,self.caps)
        self.http.request.assert_called_once()
