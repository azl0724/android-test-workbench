"""Formal CLI, real local file lease and HTTP peer. No Android or LA."""
import json
import os
import socket
import struct
import threading
import time
import unittest
from contextlib import ExitStack,contextmanager
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import Mock,patch

from workbench.cli import main
from workbench.device_lease import DeviceLease
from workbench.run_provider_channel import RunProviderChannel
from helper_terminal_fixture import owned_end


class FinalizationTests(unittest.TestCase):
    def exercise(self,mode):
        from test_driver_entry import EntryTests
        e=EntryTests();e.setUp();self.addCleanup(e.doCleanups)
        e.package=e.profile['package']=e.task['package']='com.pengyou.cloneapp'
        e.task['limits']={'max_seconds':1 if mode.startswith('late') else 5,'max_actions':10}
        e.write()
        requests=[];phases=[];exit_states=[];peers=[];lock_samples=[];runtime_entries=[]
        class Peer(BaseHTTPRequestHandler):
            def respond(self,value):
                requests.append(self.command)
                raw=json.dumps({'value':value}).encode()
                self.send_response(200);self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
            def do_POST(self):self.respond({'sessionId':'fixture'})
            def do_DELETE(self):self.respond(None)
            def log_message(self,*args):pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Peer)
        thread=threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.01},daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        class Runtime:
            process=None
            url='http://127.0.0.1:'+str(server.server_port)
            def __enter__(self):runtime_entries.append(True);return self
            def __exit__(self,*args):pass
            def verify_live(self):pass
        def channel():
            a,b=socket.socketpair();self.addCleanup(a.close);self.addCleanup(b.close)
            return RunProviderChannel(a),b
        pending,peer=channel();finished=threading.Event()
        def slow():
            peer.settimeout(3)
            # Never answer until the CLI has returned and the lock is free.
            header=peer.recv(4)
            if len(header)==4:
                raw=peer.recv(struct.unpack('!I',header)[0]);seq,op,_=json.loads(raw);peers.append(op)
                if mode=='late_prepare':
                    reply=json.dumps([seq,op,True]).encode()
                    peer.sendall(struct.pack('!I',len(reply))+reply)
                    n,=struct.unpack('!I',peer.recv(4));peers.append(json.loads(peer.recv(n))[1])
                import fcntl
                with next(lease.directory.glob('*.lock')).open('rb') as probe:
                    try:fcntl.flock(probe,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    except BlockingIOError:lock_samples.append('busy')
                    time.sleep(1.12)
                    try:fcntl.flock(probe,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    except BlockingIOError:lock_samples.append('still_busy')
                    else:lock_samples.append('free')
                if finished.wait(3):
                    try:peer.sendall(b'late')
                    except OSError:pass
        @contextmanager
        def binding(serial,lease,prepared,seconds):
            # Isolate the lifecycle following admission; no native confirmation
            # is called, simulated or used as evidence by this fixture.
            def check(end=None):
                if end is not None and mode=='invalid':raise ValueError('driver_run_lease_changed')
                if end is not None and mode=='late_send':pending.exchange('check',{},end)
                if end is not None and mode in ('lock_expired','lock_valid') and not peers:
                    held=threading.Event();checked=threading.Event()
                    def contend():
                        with client[0].lock:
                            held.set()
                            if checked.wait(2):time.sleep(.15)
                    worker=threading.Thread(target=contend);worker.start()
                    self.addCleanup(worker.join)
                    self.assertTrue(held.wait(1))
                    binding_end=time.monotonic()+(.05 if mode=='lock_expired' else 3)
                    peers.append('checked')
                    checked.set()
                    return binding_end
                return end
            def terminal(runtime,session,exchange):
                receipt=owned_end(None,None,session)
                for event in receipt['events']:
                    if len(event)==3 and event[2]=='fixture-lease':event[2]=lease.verification_key
                    if event[0] in ('cleanup_dispatch','peer_delete'):event[2]=exchange[1]
                receipt['binding']=[lease.verification_key,runtime.url,session];phases.append('terminal')
                return receipt
            try:yield check,terminal
            finally:
                phases.append('exit')
                state_file=next(lease.directory.glob('*.state'))
                exit_states.append(json.loads(state_file.read_text())['status'])
                self.assertFalse(list((e.root/'out').glob('*-driver-private/lifecycle-final.json')))
                if mode in ('exit','both'):raise OSError('fixture exit failure')
        with ExitStack() as s:
            if mode in ('lock_expired','lock_valid'):
                from workbench.ui_http import DeadlineHTTP
                client=[]
                def capture(*args):
                    client.append(DeadlineHTTP(*args))
                    return client[-1]
                s.enter_context(patch('workbench.driver_session.DeadlineHTTP',capture))
            s.enter_context(patch.dict(os.environ,HOME=str(e.root)))
            lease=DeviceLease(e.profile['serial'])
            for name in ('verify_code','verify_toolchain'):
                s.enter_context(patch('workbench.driver_session.'+name))
            s.enter_context(patch('workbench.driver_session.verify_preinstalled_helpers',return_value=pending))
            s.enter_context(patch('workbench.driver_session.ManagedAppium',return_value=Runtime()))
            if mode=='write':
                original=DeviceLease.write_state
                def write(obj,status,**kw):
                    if status=='clean':raise OSError('fixture clean write failed')
                    original(obj,status,**kw)
                s.enter_context(patch.object(DeviceLease,'write_state',write))
            if mode.startswith('deny'):
                native=s.enter_context(patch('workbench._mac_attended',create=True))
                native.console_session.return_value=1
                native.perform_run_resource.side_effect=ValueError('attended_not_authorized')
                peer.settimeout(1)
                for seq,op in enumerate(('reserve','ready','release'),1):
                    if op=='release' and mode=='deny_eof':
                        peer.shutdown(socket.SHUT_WR)
                        break
                    reply=json.dumps([seq,op,op!='release' or mode=='deny_ok']).encode()
                    peer.sendall(struct.pack('!I',len(reply))+reply)
            elif mode!='late_prepare':s.enter_context(patch('workbench.run_resource.bound_run',binding))
            else:
                never=s.enter_context(patch('workbench._mac_attended',create=True))
            s.enter_context(patch('workbench.cli.explore',side_effect=ValueError('first-work') if mode in ('both','work') else None,
                                  return_value=dict(pages=[{'id':'home','title':'Fixture'}],coverage=[],issues=[])))
            if mode.startswith('late'):
                worker=threading.Thread(target=slow,daemon=True);worker.start()
            try:
                start=time.monotonic()
                code=main(['run','--package',e.package,'--device-profile',str(e.p),'--task-config',str(e.t),'--output',str(e.root/'out')])
                if mode.startswith('late'):
                    import fcntl
                    with next(lease.directory.glob('*.lock')).open('rb') as free:fcntl.flock(free,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    self.assertLess(time.monotonic()-start,1.5)
            finally:
                finished.set()
                if mode.startswith('late'):
                    worker.join(2);self.assertEqual(lock_samples,['busy','free'])
            report=json.loads(next((e.root/'out').glob('*/report.json')).read_bytes())
            if mode=='lock_expired':
                self.assertEqual(peers,['checked'])
                self.assertEqual(requests,[])
            clean=mode in ('ok','lock_valid');self.assertEqual(code,0 if clean else 2)
            self.assertEqual(json.loads(next(lease.directory.glob('*.state')).read_text())['status'],'clean' if clean else 'active')
            if not clean:
                with self.assertRaisesRegex(ValueError,'device_quarantined'):
                    with DeviceLease(e.profile['serial']):self.fail('unexpected admission')
            if mode.startswith('deny'):
                native.perform_run_resource.assert_called_once()
                self.assertEqual((requests,runtime_entries),([],[]))
                for seq,op in enumerate(('reserve','ready','release'),1):
                    n,=struct.unpack('!I',peer.recv(4))
                    self.assertEqual(json.loads(peer.recv(n))[:2],[seq,op])
                self.assertEqual(peer.recv(1),b'')
                self.assertEqual(report['errors'],['attended_not_authorized'])
                verdict={'deny_ok':'confirmed','deny_refused':'denied','deny_eof':'unconfirmed'}
                self.assertEqual(report['provider_release']['status'],verdict[mode])
                self.assertTrue(report['cleanup_status']['quarantined'])
                return
            if mode=='late_prepare':
                self.assertEqual(peers,['reserve','ready']);self.assertEqual(requests,[])
                self.assertEqual(phases,[]);self.assertEqual(runtime_entries,[])
                never.perform_run_resource.assert_not_called()
                self.assertEqual(report['errors'],['driver_run_provider_deadline']);return
            final=json.loads(next((e.root/'out').glob('*-driver-private/lifecycle-final.json')).read_bytes())
            self.assertEqual(final['clean_decision'],clean)
            health=[json.loads(line)['data']['status'] for line in next((e.root/'out').glob('*-driver-private/journal.jsonl')).read_bytes().splitlines() if json.loads(line)['kind']=='health']
            self.assertEqual(health[-1],'finished' if clean else 'quarantined')
            if mode in ('work','write'):
                self.assertEqual(requests,['POST','DELETE'])
                self.assertTrue(report['cleanup_status']['quarantined'])
                self.assertFalse(report['cleanup_status']['clean'])
                self.assertEqual(report['errors'],['first-work' if mode=='work' else 'fixture clean write failed'])
                self.assertEqual(report['cleanup_errors'][0]['phase'],'lease_finish')
                return
            self.assertEqual(exit_states,['active'])
            if mode in ('invalid','late_send','lock_expired'):
                self.assertEqual(requests,[]);self.assertTrue(final['transport_quarantined'] and final['no_creation_sent'])
                self.assertTrue(report['cleanup_status']['quarantined'])
                events=[json.loads(line)['data'] for line in next((e.root/'out').glob('*-driver-private/journal.jsonl')).read_bytes().splitlines() if json.loads(line)['kind']=='terminal']
                self.assertEqual(len(events),1);self.assertEqual(events[0]['status'],'not_sent_binding_invalid')
                self.assertFalse(events[0]['transport_sent'])
                self.assertEqual(report['errors'],[events[0]['reason']])
                if mode=='lock_expired':self.assertEqual(events[0]['reason'],'driver_run_binding_expired')
                if mode=='late_send':self.assertEqual(peers,['check'])
            else:
                self.assertEqual(requests,['POST','DELETE']);self.assertEqual(phases,['terminal','exit'])
                if not clean:
                    self.assertEqual(report['cleanup_errors'][0]['phase'],'resource_binding_exit')
                    self.assertEqual(report['errors'],['first-work' if mode=='both' else 'fixture exit failure'])

    def test_cases(self):
        for mode in ('ok','exit','both','invalid','late_prepare','late_send'):
            with self.subTest(mode=mode):self.exercise(mode)

    def test_lease_verdict_precedes_success(self):
        for mode in ('work','write','ok'):
            with self.subTest(mode=mode):self.exercise(mode)

    def test_attended_denial_release_receipt(self):
        for mode in ('deny_ok','deny_refused','deny_eof'):
            with self.subTest(mode=mode):self.exercise(mode)

    def test_binding_expires_while_waiting_for_send_lock(self):
        self.exercise('lock_expired')

    def test_binding_outlasts_send_lock_wait(self):
        self.exercise('lock_valid')
