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
from workbench.helper_terminal import SessionWitness
from helper_terminal_fixture import owned_end


class FinalizationTests(unittest.TestCase):
    def exercise(self,mode):
        from test_driver_entry import EntryTests
        e=EntryTests();e.setUp();self.addCleanup(e.doCleanups)
        e.package=e.profile['package']=e.task['package']='com.pengyou.cloneapp'
        e.task['limits']={'max_seconds':1 if mode.startswith('late') else 5,'max_actions':10}
        e.write()
        requests=[];phases=[];exit_states=[];peers=[];lock_samples=[];runtime_entries=[]
        observed={}
        if mode.startswith('terminal_'):e.task['limits']['max_seconds']=12;e.write()
        if mode=='owner_short':e.task['limits']['max_seconds']=60;e.write()
        class Peer(BaseHTTPRequestHandler):
            def respond(self,value):
                observed[self.command]=self.headers.get('X-Workbench-'+('Create' if self.command=='POST' else 'Cleanup'))
                requests.append(self.command)
                raw=json.dumps({'value':value}).encode()
                short=mode=='short_'+self.command
                if short:raw=raw.ljust(61 if self.command=='POST' else 15)
                self.send_response(202 if mode=='accepted' and self.command=='DELETE' else 200)
                if mode.startswith('chunk_'):
                    self.send_header('Transfer-Encoding','chunked')
                    self.end_headers()
                    wire=('%x\r\n'%len(raw)).encode()+raw+b'\r\n0\r\n\r\n'
                    self.wfile.write(wire[:-2] if mode=='chunk_'+self.command else wire)
                    return
                self.send_header('Content-Length',str(len(raw)+int(short)))
                self.end_headers();self.wfile.write(raw)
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
                    # Sample after the CLI has returned and independently
                    # reacquired the lock, not at a guessed teardown time.
                    # Keep the 1.5s CLI bound and withhold the reply throughout.
                    if not finished.wait(1.5):
                        lock_samples.append('cli_timeout')
                        return
                    try:fcntl.flock(probe,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    except BlockingIOError:lock_samples.append('still_busy')
                    else:lock_samples.append('free')
                if finished.wait(3):
                    try:peer.sendall(b'late')
                    except OSError:pass
        @contextmanager
        def binding(serial,lease,prepared,seconds,platform_tools,capabilities,*,runtime,authorization,scratch):
            self.assertEqual(authorization,'fixture-grant')
            self.assertEqual(platform_tools.name,'platform-tools')
            self.assertNotIn('appium:adbPort',capabilities)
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
            def record(op):
                receipt=owned_end(None,None,'/session/fixture')
                receipt['creation_nonce']=observed['POST']
                for event in receipt['events']:
                    if len(event)==3 and event[2]=='fixture-lease':event[2]=lease.verification_key
                    if event[0] in ('cleanup_dispatch','peer_delete'):event[2]=observed.get('DELETE')
                receipt['binding']=[lease.verification_key,runtime.url,'/session/fixture']
                if op=='started':
                    receipt['events']=receipt['events'][:6]
                    if mode=='wrong_create':receipt['creation_nonce']='stale'
                    if mode=='wrong_owner':receipt['binding'][0]='stale'
                    if mode=='no_start':receipt['events'].clear()
                else:
                    phases.append('terminal')
                    if mode.startswith('terminal_'):
                        remaining=client[0].cleanup_deadline-time.monotonic()
                        time.sleep(max(0,remaining+(.12 if mode=='terminal_late' else -.149)))
                    if mode=='swap_generation':
                        receipt['generation']='H'
                        for event in receipt['events']:
                            event[:]=['H' if value=='G' else value for value in event]
                    if mode=='wrong_delete':receipt['events'][6][2]='stale'
                return receipt
            source,other=channel()
            def serve():
                with other.makefile('rb') as stream:
                    for op in ('started','terminal'):
                        header=stream.read(4)
                        if not header:return
                        seq,actual,fields=json.loads(stream.read(struct.unpack('!I',header)[0]))
                        if actual!=op or fields!={}:other.shutdown(socket.SHUT_WR);return
                        reply=json.dumps([seq,op,record(op)]).encode()
                        try:other.sendall(struct.pack('!I',len(reply))+reply)
                        except BrokenPipeError:
                            if mode!='terminal_late':raise
            observer=threading.Thread(target=serve,daemon=True)
            observer.start()
            try:yield check,SessionWitness(lease.verification_key,source,check,time.monotonic()+seconds)
            finally:
                source.sock.close()
                observer.join(1)
                phases.append('exit')
                state_file=next(lease.directory.glob('*.state'))
                exit_states.append(json.loads(state_file.read_text())['status'])
                self.assertFalse(list((e.root/'out').glob('*-driver-private/lifecycle-final.json')))
                if mode in ('exit','both'):raise OSError('fixture exit failure')
        with ExitStack() as s:
            if mode in ('lock_expired','lock_valid','terminal_early','terminal_late'):
                from workbench.ui_http import DeadlineHTTP
                client=[]
                def capture(*args):
                    client.append(DeadlineHTTP(*args))
                    return client[-1]
                s.enter_context(patch('workbench.driver_session.DeadlineHTTP',capture))
            s.enter_context(patch.dict(os.environ,HOME=str(e.root)))
            lease=DeviceLease(e.profile['serial'])
            if mode.startswith('seal_'):
                import errno
                import signal
                replace, sync, write = os.replace, os.fsync, DeviceLease.write_state
                unlink = os.unlink
                removed = []
                def publication(path, **kw):
                    if str(path).endswith('.pending') and mode=='seal_before':
                        signal.raise_signal(signal.SIGINT)
                    unlink(path,**kw)
                    if str(path).endswith('.veto') and mode=='seal_published':
                        removed.append(True)
                        signal.raise_signal(signal.SIGINT)
                    if str(path).endswith('.pending') and mode in ('seal_after','seal_after_io'):
                        removed.append(True)
                        signal.raise_signal(signal.SIGINT)
                renamed = []
                def interrupt(src, dst, **kw):
                    replace(src, dst, **kw)
                    if str(dst).endswith('.commit'):
                        renamed.append(True)
                        if mode not in ('seal_sync','seal_before','seal_after','seal_after_io','seal_published'):
                            signal.raise_signal(signal.SIGINT)
                def fault(fd):
                    if (renamed and mode == 'seal_sync' or removed and mode in ('seal_after_io','seal_published')) and os.path.samestat(
                            os.fstat(fd),lease.directory.stat()):
                        raise OSError(errno.EIO, 'seal sync')
                    sync(fd)
                def restore(obj, status, **kw):
                    if renamed and status == 'active' and mode != 'seal_interrupt':
                        raise OSError(errno.EROFS,'restore read only')
                    return write(obj,status,**kw)
                s.enter_context(patch('os.replace',interrupt))
                s.enter_context(patch('os.unlink',publication))
                s.enter_context(patch('os.fsync',fault))
                s.enter_context(patch.object(DeviceLease,'write_state',restore))
            if mode in ('sync_restore','health_sync'):
                import stat
                original_sync=os.fsync
                injected=[]
                def sync(fd):
                    if not injected:
                        if mode=='sync_restore' and stat.S_ISDIR(os.fstat(fd).st_mode):
                            files=list(lease.directory.glob('*.state'))
                            if files and json.loads(files[0].read_bytes())['status']=='clean':
                                injected.append(mode)
                                raise OSError('fixture state sync')
                        if mode=='health_sync':
                            for file in (e.root/'out').glob('*-driver-private/journal.jsonl'):
                                if os.path.samestat(file.stat(),os.fstat(fd)) and b'"finished"' in file.read_bytes():
                                    injected.append(mode)
                                    raise OSError('fixture health sync')
                    original_sync(fd)
                s.enter_context(patch('os.fsync',sync))
                write_state=DeviceLease.write_state
                def restore(obj,status,**kw):
                    if mode=='sync_restore' and injected and status=='active':
                        raise OSError('fixture rollback')
                    return write_state(obj,status,**kw)
                s.enter_context(patch.object(DeviceLease,'write_state',restore))
            if mode in ('work_finish','work_close'):
                from workbench.driver_entry import TransportLedger
                append,close=TransportLedger.append,TransportLedger.close
                def append_event(obj,kind,**data):
                    if mode=='work_finish' and kind=='finish':raise OSError('fixture finish')
                    append(obj,kind,**data)
                def close_log(obj):
                    close(obj)
                    if mode=='work_close':raise OSError('fixture close')
                s.enter_context(patch.object(TransportLedger,'append',append_event))
                s.enter_context(patch.object(TransportLedger,'close',close_log))
            for name in ('verify_code','verify_toolchain'):
                s.enter_context(patch('workbench.driver_session.'+name))
            if mode=='owner_short':
                from test_owner_budget import local_plan
                s.enter_context(patch('workbench.local_run_provider._installed_station',
                                      return_value=local_plan(e.profile)))
            else:
                s.enter_context(patch('workbench.driver_session.prepare_run_channel',return_value=pending))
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
            exploration=s.enter_context(patch('workbench.cli.explore',side_effect=ValueError('first-work') if mode=='both' or mode.startswith('work') else None,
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
            clean=mode in ('ok','lock_valid','terminal_early','chunk_ok','owner_short');self.assertEqual(code,0 if clean else 2)
            persisted=json.loads(next(lease.directory.glob('*.state')).read_text())
            if mode in ('seal_before','seal_after','seal_after_io','seal_published'):
                import subprocess, sys
                self.assertEqual(requests,['POST','DELETE'])
                self.assertEqual(report['errors'],['KeyboardInterrupt'])
                # Independent interpreter; no injected filesystem errors.
                child=subprocess.run([sys.executable,'-c',"""
from workbench.device_lease import DeviceLease, LeaseBlocked
import sys
lease=DeviceLease(sys.argv[1],sys.argv[2])
try: print(lease.inspect_prior_state())
except LeaseBlocked as e: print(e)
try:
    with lease: print('acquired')
except LeaseBlocked as e: print(e)
""",e.profile['serial'],str(lease.directory)],capture_output=True,text=True,check=True,timeout=5)
                committed=mode in ('seal_after','seal_published')
                self.assertEqual(child.stdout.splitlines(),['prior_clean_record','acquired'] if committed
                                 else ['device_quarantined']*2)
                self.assertEqual(report['cleanup_status']['clean'],committed)
                self.assertEqual(report['cleanup_status']['quarantined'],not committed)
                if mode=='seal_after_io':
                    self.assertEqual([(x['phase'],x['type']) for x in report['cleanup_errors']],
                                     [('lifecycle_finalize','KeyboardInterrupt'),('lease_reconcile','OSError'),
                                      ('lease_restore','OSError')])
                elif not committed:
                    self.assertEqual([x['phase'] for x in report['cleanup_errors']],
                                     ['lifecycle_finalize','lease_restore'])
                return
            if mode not in ('sync_restore','seal_readonly','seal_sync'):
                self.assertEqual(persisted['status'],'clean' if clean else 'active')
            if clean:
                self.assertEqual(lease.inspect_prior_state(),'prior_clean_record')
            else:
                with self.assertRaisesRegex(ValueError,'device_quarantined'):lease.inspect_prior_state()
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
            if mode.startswith('seal_'):
                self.assertEqual(renamed,[True])
                self.assertEqual(requests,['POST','DELETE'])
                self.assertTrue(report['cleanup_status']['quarantined'])
                self.assertFalse(report['cleanup_status']['clean'])
                self.assertEqual(report['cleanup_errors'][0]['type'],
                                 'OSError' if mode=='seal_sync' else 'KeyboardInterrupt')
                self.assertEqual([x['phase'] for x in report['cleanup_errors']],
                                 ['lifecycle_finalize'] + ([] if mode=='seal_interrupt' else ['lease_restore']))
                return lease
            self.assertEqual(final['clean_decision'],clean)
            if clean:
                self.assertEqual(final['requires_commit'],persisted['decision'])
                self.assertEqual(next(lease.directory.glob('*.commit')).read_text(),persisted['decision'])
            health=[json.loads(line)['data']['status'] for line in next((e.root/'out').glob('*-driver-private/journal.jsonl')).read_bytes().splitlines() if json.loads(line)['kind']=='health']
            self.assertEqual(health[-1],'finished' if clean else 'quarantined')
            if mode in ('sync_restore','health_sync','work_finish','work_close'):
                self.assertTrue(report['cleanup_status']['quarantined'])
                self.assertFalse(report['cleanup_status']['clean'])
                phases=[item['phase'] for item in report['cleanup_errors']]
                if mode.startswith('work'):
                    self.assertEqual(report['errors'],['first-work'])
                    self.assertIn('journal_'+mode.split('_')[1],phases)
                else:
                    self.assertEqual(injected,[mode])
                    self.assertNotIn('finished',health)
                    self.assertEqual(report['errors'],['fixture state sync' if mode=='sync_restore' else 'fixture health sync'])
                    if mode=='sync_restore':
                        self.assertEqual(phases,['lease_finish','lease_restore'])
                return
            if mode in ('work','write'):
                self.assertEqual(requests,['POST','DELETE'])
                self.assertTrue(report['cleanup_status']['quarantined'])
                self.assertFalse(report['cleanup_status']['clean'])
                self.assertEqual(report['errors'],['first-work' if mode=='work' else 'fixture clean write failed'])
                self.assertEqual(report['cleanup_errors'][0]['phase'],'lease_finish')
                return
            self.assertEqual(exit_states,['active'])
            if mode in ('short_POST','short_DELETE','chunk_POST','chunk_DELETE','accepted','terminal_late'):
                self.assertEqual(requests,['POST'] if mode.endswith('_POST') else ['POST','DELETE'])
                self.assertEqual(exploration.call_count,0 if mode.endswith('_POST') else 1)
                status=report['cleanup_status']
                self.assertTrue(status['quarantined'])
                self.assertEqual(status['delete_confirmed'],mode=='terminal_late')
                self.assertEqual(final['cleanup_acknowledged'],mode=='terminal_late')
                if mode=='accepted':
                    self.assertTrue(status['delete_accepted'])
                    self.assertTrue(final['delete_accepted'])
                    journal=next((e.root/'out').glob('*-driver-private/journal.jsonl'))
                    rows=[json.loads(line) for line in journal.read_bytes().splitlines()]
                    last=[r['data'] for r in rows if r['kind']=='terminal'][-1]
                    self.assertEqual(last['http_status'],202)
                    self.assertEqual(last['evidence'],dict(accepted=True,acknowledged=False))
                if mode=='terminal_late':self.assertEqual(phases,['terminal','exit'])
                return
            if mode in ('wrong_create','wrong_owner','no_start','swap_generation','wrong_delete'):
                early=mode in ('wrong_create','wrong_owner','no_start')
                self.assertEqual(requests,['POST'] if early else ['POST','DELETE'])
                self.assertTrue(report['cleanup_status']['quarantined'])
                if early:self.assertEqual(report['errors'],['driver_helper_start_unverified'])
                else:self.assertEqual(report['cleanup_errors'][0]['phase'],'helper_terminal')
                return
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

    def test_owner_short_task_and_terminal(self):
        self.exercise('owner_short')

    def test_complete_framing_and_delete_status(self):
        for mode in ('short_POST','short_DELETE','accepted','ok'):
            with self.subTest(mode=mode):self.exercise(mode)

    def test_chunk_final_empty_line_required(self):
        for mode in ('chunk_POST','chunk_DELETE','chunk_ok'):
            with self.subTest(mode=mode):self.exercise(mode)

    def test_terminal_within_original_delete_window(self):
        for mode in ('terminal_early','terminal_late'):
            with self.subTest(mode=mode):self.exercise(mode)

    def test_session_witness(self):
        for mode in ('wrong_create','wrong_owner','no_start','swap_generation','wrong_delete'):
            with self.subTest(mode=mode):self.exercise(mode)

    def test_cases(self):
        for mode in ('ok','exit','both','invalid','late_prepare','late_send'):
            with self.subTest(mode=mode):self.exercise(mode)

    def test_renamed_seal_is_provisional_until_directory_sync(self):
        for mode in ('seal_readonly','seal_sync','seal_interrupt','ok'):
            with self.subTest(mode=mode):
                lease=self.exercise(mode)
                if lease:
                    # Re-open after fault injection is removed as well.
                    self.assertTrue((lease.directory/(lease.key+'.state')).is_file())
                    with self.assertRaisesRegex(ValueError,'device_quarantined'):lease.inspect_prior_state()
                    with self.assertRaisesRegex(ValueError,'device_quarantined'):lease.__enter__()

    def test_interrupt_on_both_sides_of_publication(self):
        for mode in ('seal_before','seal_after','seal_after_io','seal_published'):
            with self.subTest(mode=mode):self.exercise(mode)

    def test_unsealed_legacy_clean_is_not_a_release(self):
        import tempfile
        for stale in (False, True):
            with self.subTest(stale=stale), tempfile.TemporaryDirectory() as root:
                lease=DeviceLease('fixture',root)
                with lease:
                    lease.write_state('clean')
                state=lease.directory/(lease.key+'.state')
                raw=state.read_bytes()
                if stale:
                    (lease.directory/(lease.key+'.commit')).write_bytes(b'a'*64)
                with self.assertRaisesRegex(ValueError,'device_quarantined'):lease.inspect_prior_state()
                with self.assertRaisesRegex(ValueError,'device_quarantined'):lease.__enter__()
                self.assertEqual(state.read_bytes(),raw)

    def test_lease_verdict_precedes_success(self):
        for mode in ('work','write','ok'):
            with self.subTest(mode=mode):self.exercise(mode)

    def test_attended_denial_release_receipt(self):
        for mode in ('deny_ok','deny_refused','deny_eof'):
            with self.subTest(mode=mode):self.exercise(mode)

    def test_commit_and_ledger_failure_boundaries(self):
        for mode in ('sync_restore','health_sync','work_finish','work_close'):
            with self.subTest(mode=mode):self.exercise(mode)

    def test_binding_expires_while_waiting_for_send_lock(self):
        self.exercise('lock_expired')

    def test_binding_outlasts_send_lock_wait(self):
        self.exercise('lock_valid')
