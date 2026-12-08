import hashlib
import socket
import struct
import threading
import time
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import Mock, patch

from workbench.attended_identity import attend
from workbench.identity_observation import ReadBinding
from workbench.recovery_identity import identity_snapshot
from workbench.retained_identity import _FRAME, _parse, _Selected


class RetainedTests(unittest.TestCase):
    resource=hashlib.sha256(b'fixture').hexdigest()
    sample=b'name=.Main\npackageName=com.pengyou.cloneapp\nlabelRes=0x0 nonLocalizedLabel=Fixture icon=0x0\n--VERSION--\nversionCode=7 x\nversionName=one\n'

    def test_production_dispatch_on_same_stream_only(self):
        requests=[]
        with self.pair() as (sock,peer):
            @contextmanager
            def selected(*args):
                yield sock,{'reply':'OKAY','transport_id':7},lambda:None,lambda:None
            def answer():
                peer.settimeout(2)
                raw=b''
                while len(raw)<len(_FRAME):
                    b=peer.recv(len(_FRAME)-len(raw))
                    if not b:break
                    raw+=b
                requests.append(raw)
                peer.sendall(b'OKAY'+struct.pack('<BI',1,len(self.sample))+self.sample+
                             struct.pack('<BI',3,1)+b'\0')
            def authorize(op):
                self.assertFalse(requests)
                return op._consume()
            worker=threading.Thread(target=answer);worker.start()
            with patch('workbench.retained_identity.retained_selection',selected), \
                    patch('workbench._mac_attended',Mock(perform=authorize,console_session=lambda:42),create=True):
                result=identity_snapshot(self.resource,'a'*64,lambda:None,attended_serial='fixture')
            worker.join(3)
            self.assertEqual(requests,[_FRAME]);self.assertEqual(result['fields']['version_code'],7)

    @contextmanager
    def pair(self):
        a,b=socket.socketpair()
        with a,b:yield a,b

    def test_bad_type_range_slow_binding_changed_console_or_missing_tool(self):
        b=ReadBinding(self.resource,'a'*64,'b'*64,1,0)
        for fault in ('boolean','float','large','slow','console','absent'):
            with self.subTest(fault=fault):
                ch=Mock();native=Mock();now=[1.0]
                session=iter([3,4] if fault=='console' else [3]*10)
                native.console_session.side_effect=lambda:next(session)
                def binding():
                    if fault=='slow':now[0]=5.0
                    return {'boolean':replace(b,user=False),'float':replace(b,transport=1.0),
                            'large':replace(b,transport=2**64)}.get(fault,b)
                ch.binding.side_effect=binding
                if fault=='absent':ch.read_fixed_identity=None
                with patch('workbench._mac_attended',native,create=True), \
                        patch('workbench.attended_identity.time.monotonic',lambda:now[0]):
                    with self.assertRaises(ValueError):
                        attend('fixture',b,ch,lambda:None,4)
                native.perform.assert_not_called()
                if fault!='absent':ch.read_fixed_identity.assert_not_called()

    def test_no_resource_label_guess(self):
        with self.assertRaisesRegex(ValueError,'text_unconfirmed'):
            _parse(self.sample.replace(b'labelRes=0x0',b'labelRes=0x123'))

    def test_missing_reader_audit(self):
        @contextmanager
        def selected(*args):yield object()
        with patch('workbench.recovery_identity._installed_dispatcher',
                   return_value=Mock(open_fixed_identity=selected)),patch('workbench.attended_identity.attend') as ui:
            self.assertEqual(identity_snapshot(self.resource,'a'*64,lambda:None,attended_serial='fixture'),
                {'status':'not_dispatched','reason':'identity_fixed_reader_unavailable',
                 'confirmation_requests':0,'guest_sends':0})
            ui.assert_not_called()

    def test_last_console_change_consumes_without_sending(self):
        b=ReadBinding(self.resource,'a'*64,'b'*64,7,0)
        deadline=time.monotonic()+2
        with self.pair() as (s,p):
            ch=_Selected(s,b,lambda:None,deadline,lambda:None)
            with self.assertRaisesRegex(ValueError,'console_changed'):
                ch.read_fixed_identity(b,deadline,Mock(side_effect=ValueError('attended_console_changed')))
            with self.assertRaisesRegex(ValueError,'binding_changed'):
                ch.read_fixed_identity(b,deadline,lambda:None)
            p.setblocking(False)
            with self.assertRaises(BlockingIOError):p.recv(1)
