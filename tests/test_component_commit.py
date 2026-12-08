import hashlib
import json
import socket
import struct
import subprocess
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock,patch

from workbench import component_commit as cc
from workbench.device_lease import DeviceLease,LeaseBlocked
from workbench.lease_recovery import inspect_quarantine


def packet(kind,data):return struct.pack('<BI',kind,len(data))+data
GOOD=b'com.pengyou.cloneapp/.Fixture\n'
def reply(value=GOOD,exitcode=0):
    return b'OKAY'+packet(1,value)+packet(3,bytes([exitcode]))


class CommitTests(unittest.TestCase):
    def run_case(self,*,wire=None,fault='',lease=False):
        client,peer=socket.socketpair()
        self.addCleanup(peer.close);self.addCleanup(client.close)
        sock=Mock(wraps=client)
        sent=[];state=dict(invalid=False);reports=[]
        def send(raw):
            sent.append(raw)
            n=client.send(raw[:5] if fault=='short' else raw)
            self.assertEqual(peer.recv(len(raw)),raw[:n])
            peer.sendall(reply() if wire is None else wire)
            peer.shutdown(socket.SHUT_WR)
            return n
        sock.send.side_effect=send
        def guard():
            if fault=='before_timeout':raise subprocess.TimeoutExpired('fixture',1)
            if state['invalid']:raise ValueError('component_binding')
            if lease:
                with self.assertRaisesRegex(LeaseBlocked,'device_busy'):
                    inspect_quarantine(dev)
        def owner():
            if fault=='after_timeout':raise subprocess.TimeoutExpired('fixture',1)
            guard()
        @contextmanager
        def selected(*args):
            guard()
            try:yield sock,{'reply':'OKAY','transport_id':4},guard,owner
            finally:client.close()
        def console():return 7
        def perform(op):
            if fault=='cancel':
                t=threading.Thread(target=op.cancel);t.start();t.join(1)
            if fault=='revoked':state['invalid']=True
            if fault=='expired':
                with patch('workbench.guest_baseline.time.monotonic',return_value=op.deadline+1):
                    op._consume()
            op._consume()
            if fault=='duplicate':
                with self.assertRaisesRegex(ValueError,'consumed'):op._consume()
            if fault=='cancel_after':op.cancel()
        def save(record,last):
            if fault=='publish_change':state['invalid']=True
            last()
            reports.append(record)
        with patch.object(cc,'retained_selection',selected), \
                patch('workbench._mac_attended',Mock(console_session=console,perform_component=perform),create=True):
            if lease:
                with tempfile.TemporaryDirectory() as d:
                    dev=DeviceLease('fixture',Path(d)/'leases')
                    with dev:pass
                    st=next(dev.directory.glob('*.state'));before=st.read_bytes()
                    with patch('workbench.lease_recovery.identity_snapshot',side_effect=AssertionError), \
                            patch('workbench.lease_recovery.automation_listener_snapshot',side_effect=AssertionError):
                        reason=inspect_quarantine(dev,component_serial='fixture')
                    self.assertEqual(reason,'launcher_component_observed')
                    self.assertEqual(st.read_bytes(),before)
                    r=json.loads(next(dev.directory.glob('*.reconcile.*')).read_text())['current']['launcher_component_query']
            else:
                r=cc.observe_and_publish('fixture',hashlib.sha256(b'fixture').hexdigest(),lambda:None,save)
                self.assertEqual(reports,[r])
        return r,sent

    def test_one_frame_on_native_callback_and_same_recovery_lock(self):
        for lease in (False,True):
            r,sent=self.run_case(fault='duplicate',lease=lease)
            self.assertEqual(sent,[cc._FRAME])
            self.assertEqual(r,{'status':'observed','send_phase':'confirmed',
                                'fields':{'launcher_component':GOOD.decode().strip()}})

    def test_cancel_and_precommit_failures(self):
        for fault in ('cancel','revoked','expired','before_timeout'):
            with self.subTest(fault=fault):
                r,sent=self.run_case(fault=fault)
                self.assertEqual((r['send_phase'],sent),('not_sent',[]))
                if fault in ('expired','before_timeout'):self.assertEqual(r['reason'],'component_deadline')

    def test_one_short_write_and_postcommit_discard(self):
        for fault,phase in [('short','possibly_sent'),('after_timeout','committed_unconfirmed'),
                            ('publish_change','committed_unconfirmed'),('cancel_after','committed_unconfirmed')]:
            r,sent=self.run_case(fault=fault)
            self.assertEqual((r['send_phase'],len(sent)),(phase,1))
            self.assertNotIn('fields',r)
            if fault=='after_timeout':self.assertEqual(r['reason'],'component_deadline')

    def test_bad_wire_never_confirms_absence(self):
        for data in (b'FAIL',b'OKAY'+b'\1',reply(b'wrong/.Main\n'),reply(GOOD,51),
                     reply(b'No activities found\n'),reply(GOOD+GOOD),reply()+b'!',reply(b''),
                     b'OKAY'+packet(2,b'err')+packet(3,b'\0')):
            with self.subTest(data=data):
                r,sent=self.run_case(wire=data)
                self.assertEqual((r['send_phase'],len(sent)),('committed_unconfirmed',1))
                self.assertNotIn('fields',r)

    def test_source_scope_and_wrong_user(self):
        fixture="""am(){ echo "$U"; }; cmd(){ [ "$*" = "package query-activities --components --user 0 -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -p com.pengyou.cloneapp" ] || exit 66; echo "$C"; }; """
        for user,value,ok in [('0',GOOD.decode().strip(),True),('10','other/.A',False),
                              ('0','other/.A',False),('0','No activities found',False)]:
            r=subprocess.run(['/bin/bash','-c',fixture+cc._COMMAND],env={'U':user,'C':value},capture_output=True)
            self.assertEqual(r.stdout,GOOD if ok else b'')
            self.assertEqual(r.returncode==0,ok)

    def test_native_method_missing_blocks_before_select(self):
        saved=[]
        with patch('workbench._mac_attended',object(),create=True),patch.object(cc,'retained_selection') as select_:
            result=cc.observe_and_publish('fixture',hashlib.sha256(b'fixture').hexdigest(),lambda:None,
                                          lambda record,check:saved.append(record))
            select_.assert_not_called()
        self.assertEqual(result,{'status':'unconfirmed','send_phase':'not_sent',
                                 'reason':'component_native_unavailable'})
        self.assertEqual(saved,[result])
