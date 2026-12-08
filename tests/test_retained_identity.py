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
    sample=b'name=.Main\npackageName=com.pengyou.cloneapp\nlabel=Fixture\n--VERSION--\nversionCode=7\nversionName=one\n--END--\n'

    def test_synthetic_dispatch_on_same_stream_only(self):
        result=self.dispatch(self.sample)
        self.assertEqual(result['status'],'observed')
        self.assertEqual(result['fields']['launcher_label'],'Fixture')

    def dispatch(self,sample,*,code=0,extra=b'',post_change=False):
        requests=[]
        with self.pair() as (sock,peer):
            @contextmanager
            def selected(*args):
                def owner():
                    if post_change:raise ValueError('identity_binding_changed')
                yield _Selected(sock,ReadBinding(self.resource,args[2],'b'*64,7,0),lambda:None,args[4],owner)
            def answer():
                peer.settimeout(2)
                raw=b''
                while len(raw)<len(_FRAME):
                    b=peer.recv(len(_FRAME)-len(raw))
                    if not b:break
                    raw+=b
                requests.append(raw)
                peer.sendall(b'OKAY'+struct.pack('<BI',1,len(sample))+sample+
                             struct.pack('<BI',3,1)+bytes([code])+extra)
                peer.shutdown(socket.SHUT_WR)
            def authorize(op):
                self.assertFalse(requests)
                return op._consume()
            worker=threading.Thread(target=answer);worker.start()
            with patch('workbench.retained_identity.open_attended',selected), \
                    patch('workbench._mac_attended',Mock(perform=authorize,console_session=lambda:42),create=True):
                result=identity_snapshot(self.resource,'a'*64,lambda:None,attended_serial='fixture')
            worker.join(3)
            self.assertEqual(requests,[_FRAME]);return result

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
        row=b'label=Fixture\n'
        for replacement in (b'',):
            r=self.dispatch(self.sample.replace(row,replacement))
            self.assertEqual(r['status'],'partially_observed')
            self.assertEqual(r['reason'],'identity_partial_launcher_label_unavailable')
            self.assertEqual(r['fields'],dict(package='com.pengyou.cloneapp',activity='.Main',
                             version_code=7,version_name='one',launcher_label=None))
            self.assertEqual(r['unavailable_fields'],['launcher_label'])

    def test_contamination_wrong_user_generation_or_exit_yields_no_fields(self):
        for old,new in [(b'packageName=com.pengyou.cloneapp',b'packageName=wrong'),
                        (b'name=.Main',b'name=.Main\nname=.Other'),
                        (b'--END--\n',b''),(b'--VERSION--',b'unexpected\n--VERSION--'),
                        (b'label=Fixture',b'label=null'),(b'versionCode=7',b'versionCode=7evil')]:
            self.assertNotIn('fields',self.dispatch(self.sample.replace(old,new)))
        for kw in (dict(code=51),dict(code=52),dict(extra=b'X'),dict(post_change=True)):
            self.assertNotIn('fields',self.dispatch(self.sample,**kw))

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

    def test_revocation_during_final_check_no_bytes(self):
        for revoked in ('service','recovery'):
            live={'service':True,'recovery':True}
            def guard():
                if not all(live.values()):raise ValueError('identity_binding_changed')
            b=ReadBinding(self.resource,'a'*64,'b'*64,7,0)
            deadline=time.monotonic()+1
            with self.pair() as (s,p):
                ch=_Selected(s,b,guard,deadline,guard)
                with self.assertRaisesRegex(ValueError,'binding_changed'):
                    ch.read_fixed_identity(b,deadline,lambda:live.update({revoked:False}))
                self.assertEqual(ch.send_phase,'not_sent')
                p.setblocking(False)
                with self.assertRaises(BlockingIOError):p.recv(1)

    def test_stock_gate_and_old_reader_before_confirmation(self):
        native=Mock()
        with patch('workbench._mac_attended',native,create=True):
            r=identity_snapshot(self.resource,'a'*64,lambda:None,attended_serial='fixture')
            self.assertEqual((r['reason'],r['guest_sends']),('identity_atomic_dispatch_unavailable',0))
            @contextmanager
            def legacy(*args):yield Mock(read_fixed_identity=lambda expected,deadline:None)
            with patch('workbench.retained_identity.open_attended',legacy):
                r=identity_snapshot(self.resource,'a'*64,lambda:None,attended_serial='fixture')
            self.assertEqual((r['reason'],r['confirmation_requests']),('identity_fixed_reader_unavailable',0))
            native.perform.assert_not_called()

    def test_timeout_phase_at_actual_write_boundary(self):
        for fault,want in [('guard','not_sent'),('send','possibly_sent'),('reply','frame_sent')]:
            b=ReadBinding(self.resource,'a'*64,'b'*64,7,0)
            @contextmanager
            def selected(*args):
                with self.pair() as (s,p):
                    sock=Mock(wraps=s)
                    sock.fileno.side_effect=s.fileno
                    if fault=='send':sock.send.side_effect=TimeoutError()
                    sock.recv.side_effect=TimeoutError()
                    def guard():
                        if fault=='guard':raise TimeoutError()
                    yield _Selected(sock,b,guard,args[4],guard)
            native=Mock(perform=lambda op:op._consume(),console_session=lambda:1)
            with patch('workbench.retained_identity.open_attended',selected), \
                    patch('workbench._mac_attended',native,create=True):
                r=identity_snapshot(self.resource,'a'*64,lambda:None,attended_serial='fixture')
            self.assertEqual((r['reason'],r['send_phase']),('identity_deadline',want))
