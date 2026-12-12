import hashlib
import io
import json
import os
import signal
import stat
import socket
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout, ExitStack
from pathlib import Path
from unittest.mock import Mock,patch

from workbench import component_commit as cc
from workbench.component_journal import interpret
from workbench import transport_selection as ts
from workbench.cli import main
from workbench.reader_config import SCOPE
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
            response=reply() if wire is None else wire
            if fault.startswith('source_'):
                with tempfile.TemporaryDirectory() as directory:
                    count=Path(directory)/'count'
                    fixture="""am(){
side=first; if [ -e "$COUNT.user" ]; then side=last; else : > "$COUNT.user"; fi
case "$MODE" in "source_${side}_truncated") printf 0;;
"source_${side}_stderr") printf '0\\n'; printf incomplete >&2;;
"source_${side}_exit") echo 0; return 1;; *) echo 0;; esac
}; cmd(){
echo q >> "$COUNT"
case "$MODE" in source_truncated) printf %s "$C";; source_extra_lf) printf '%s\\n\\n' "$C";;
source_stderr) echo "$C"; echo incomplete >&2;; *) echo "$C";; esac
}; """
                    proc=subprocess.run(['/bin/bash','-c',fixture+cc._COMMAND],capture_output=True,
                        env=dict(PATH='/usr/bin:/bin',COUNT=str(count),C=GOOD.decode().rstrip(),MODE=fault))
                    self.assertEqual(count.read_text() if count.exists() else '',
                                     '' if fault.startswith('source_first_') else 'q\n')
                    self.assertEqual(proc.stderr,b'')
                    if fault!='source_ok':self.assertEqual(proc.stdout,b'')
                    response=reply(proc.stdout,proc.returncode)
            peer.sendall(response)
            peer.shutdown(socket.SHUT_WR)
            return n
        sock.send.side_effect=send
        def guard():
            if fault in ('before_timeout','sigint_unsent_failure_sync'):raise subprocess.TimeoutExpired('fixture',1)
            if fault=='pre_listener_timeout':
                with patch.object(ts,'_listener',return_value=('timeout',None)):ts._listener_sample(1)
            if state['invalid']:raise ValueError('component_binding')
            if lease:
                with self.assertRaisesRegex(LeaseBlocked,'device_busy'):
                    inspect_quarantine(dev)
        def owner():
            if fault=='after_timeout':raise subprocess.TimeoutExpired('fixture',1)
            if fault=='post_listener_timeout':
                with patch.object(ts,'_listener',return_value=('timeout',None)):ts._listener_sample(1)
            if fault=='peer_changed':raise ValueError('guest_selection_peer_changed')
            guard()
        @contextmanager
        def selected(*args):
            stage=args[2]
            if fault=='codesign_timeout':
                def timeout():raise subprocess.TimeoutExpired(['/usr/bin/codesign','fixture'],5)
                ts.measured(stage,'image',timeout)
            stage('checking_listener')
            if fault=='listener_slow':
                time.sleep(.015)
                raise TimeoutError()
            guard()
            stage('verifying_reply')
            try:yield sock,{'reply':'OKAY','transport_id':4},guard,owner
            finally:client.close()
        def console():return 7
        def perform(op):
            if fault.startswith('signalled_'):
                from workbench.component_journal import _NATIVE
                op.pending()
                op.pending()
                op.native_snapshot=dict.fromkeys(_NATIVE,0)
                op.native_snapshot.update(signalled=1,reply_seen=1,ok=1,wait_count=1,guard_count=1)
                def expire():
                    with patch('workbench.guest_baseline.time.monotonic',return_value=op.deadline+1):
                        op.pending()
                if fault=='signalled_poll':expire()
                op.pending()
                op._final_guard()
                if fault=='signalled_final':expire()
                op.pending()
            if fault=='peer_timeout':
                def timeout():raise subprocess.TimeoutExpired(['/usr/sbin/lsof','fixture'],1)
                op.guard=lambda:ts.measured(op.stage,'peer',timeout)
                op.pending()
            if fault=='native_slow':
                for _ in range(3):op.pending()
                time.sleep(.015)
                raise TimeoutError()
            if fault=='native_negative':raise ValueError('attended_not_authorized')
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
                with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,HOME=d):
                    dev=DeviceLease('fixture')
                    with dev:pass
                    st=next(dev.directory.glob('*.state'));before=st.read_bytes()
                    cfg=Path(d)/'config'
                    cfg.write_text(json.dumps(dict(SCOPE,serial='fixture',sdk=d)));cfg.chmod(0o600)
                    fsync=os.fsync;open_file=os.open;interrupts=[]
                    handoff=fault in ('sigint_fd_success','sigint_fd_failure')
                    background_sync=fault in ('sigint_bg_received','sigint_bg_failure')
                    ready=threading.Event();go=threading.Event();sent_signal=threading.Event()
                    scratch=[];register=ExitStack.callback
                    original_sigint=signal.getsignal(signal.SIGINT)
                    write=os.write
                    def terminal_write(fd,data):
                        event=json.loads(data)['event']
                        if fault.startswith('swapped') and event=='candidate':
                            path,=dev.directory.glob('*.reconcile.*')
                            os.rename(path,Path(d)/'owned')
                            other=Path(d)/'other';other.write_bytes(b'second fixture')
                            state['foreign']=other.stat();os.rename(other,path)
                        if fault=='swapped_no_invalidation' and event=='final':
                            raise OSError('fixture failure during invalidation')
                        if fault=='swapped_torn_invalidation' and event=='final':
                            return write(fd,data[:1])
                        if fault in ('sigint_success_append','sigint_failure_append') and not interrupts:
                            if event in ('final','candidate'):
                                interrupts.append(True);os.kill(os.getpid(),signal.SIGINT)
                        return write(fd,data)
                    def sender():
                        signal.pthread_sigmask(signal.SIG_UNBLOCK,{signal.SIGINT})
                        ready.set()
                        if go.wait(5):
                            os.kill(os.getpid(),signal.SIGINT)
                            sent_signal.set()
                    if handoff or background_sync:
                        worker=threading.Thread(target=sender)
                        worker.start();self.addCleanup(worker.join,6)
                        self.assertTrue(ready.wait(2))
                    def before_open(path,flags,*args,**kwargs):
                        if (fault=='sigint_before_create' and not interrupts and flags & os.O_CREAT
                                and '.reconcile.' in str(path)):
                            interrupts.append(True);os.kill(os.getpid(),signal.SIGINT)
                        fd=open_file(path,flags,*args,**kwargs)
                        if handoff and flags & os.O_CREAT and '.reconcile.' in str(path):
                            scratch.append(fd)
                        return fd
                    def registered(stack,fn,*args,**kwargs):
                        answer=register(stack,fn,*args,**kwargs)
                        if handoff and not interrupts and fn is os.close and args==tuple(scratch):
                            interrupts.append(True);go.set()
                            self.assertTrue(sent_signal.wait(2))
                        return answer
                    def sync(fd):
                        fsync(fd)
                        if fault=='candidate_sync_error' and stat.S_ISREG(os.fstat(fd).st_mode):
                            if json.loads(os.pread(fd,8192,0).splitlines()[-1])['event']=='candidate':
                                raise OSError('injected durability uncertainty')
                        if not interrupts and stat.S_ISREG(os.fstat(fd).st_mode):
                            tail=json.loads(os.pread(fd,8192,0).splitlines()[-1])['event']
                            if ((fault=='sigint_before_link' and tail=='received') or
                                (fault in ('sigint_failure_sync','sigint_unsent_failure_sync') and tail=='final')):
                                interrupts.append(True);os.kill(os.getpid(),signal.SIGINT)
                            if ((fault=='sigint_bg_received' and tail=='received') or
                                (fault=='sigint_bg_failure' and tail=='final')):
                                interrupts.append(True);go.set();self.assertTrue(sent_signal.wait(2))
                    with patch('workbench.lease_recovery.identity_snapshot',side_effect=AssertionError), \
                            patch('workbench.lease_recovery.automation_listener_snapshot',side_effect=AssertionError), \
                            patch('workbench.lease_recovery.os.open',before_open), \
                            patch('workbench.component_journal.os.write',terminal_write), \
                            patch.object(ExitStack,'callback',registered), \
                            patch('workbench.lease_recovery.os.fsync',sync),redirect_stderr(io.StringIO()) as stderr, \
                            tempfile.TemporaryFile('w+b') as binary,redirect_stdout(binary):
                        code=main(['inspect-quarantine','--guest-read-config',str(cfg),'--attended-launcher-component'])
                        binary.seek(0);receipt=binary.read()
                    self.assertEqual(code,2)
                    self.assertIs(signal.getsignal(signal.SIGINT),original_sigint)
                    self.assertEqual(bool(interrupts),fault.startswith('sigint_'))
                    self.assertEqual(st.read_bytes(),before)
                    audit,=dev.directory.glob('*.reconcile.*')
                    self.assertFalse(audit.name.endswith('.tmp'))
                    if fault.startswith('swapped'):
                        self.assertTrue(os.path.samestat(audit.stat(),state['foreign']))
                        self.assertEqual(audit.read_bytes(),b'second fixture')
                        audit=Path(d)/'owned'
                        self.assertNotIn('component',json.loads(receipt))
                    raw=audit.read_bytes()
                    self.journal_receipt=(raw,receipt)
                    self.assertNotIn(GOOD.strip(),raw)
                    events=[json.loads(line) for line in raw.split(b'\n')[:-1]]
                    self.assertEqual(events[0]['event'],'intent')
                    self.assertEqual(events[0]['inode'],[audit.stat().st_dev,audit.stat().st_ino])
                    self.assertNotIn('fields',interpret(raw))
                    r=interpret(raw,receipt)
                    if r['status']=='observed':
                        self.assertEqual([e['event'] for e in events],['intent','received','candidate'])
                        for bad in (receipt[:-1],receipt+receipt,receipt.replace(GOOD.strip(),b'wrong/.Main')):
                            self.assertNotIn('fields',interpret(raw,bad))
                        self.assertNotIn('fields',interpret(raw+b'{',receipt))
                    if fault.startswith('swapped'):
                        self.assertEqual(interpret(raw)['send_phase'],'committed_unconfirmed')
                    self.assertIn(r.get('reason','launcher_component_observed'),stderr.getvalue())
            else:
                r=cc.observe_and_publish('fixture',hashlib.sha256(b'fixture').hexdigest(),lambda:None,save)
                self.assertEqual(reports,[r])
        return r,sent

    def test_private_stage_receipts_without_display_assumptions(self):
        for fault,last,delay in [('listener_slow','checking_listener',True),
                                 ('native_slow','native_poll_return',True),
                                 ('native_negative','negative_callback_path',False),
                                 ('expired','pre_send_guard',False),('','publication_guard',False)]:
            with self.subTest(fault=fault):
                result,sent=self.run_case(fault=fault,lease=True)
                raw,wire=self.journal_receipt
                data=json.loads(wire)
                trace=data['timing']
                self.assertEqual(trace['terminal_stage'],last)
                self.assertEqual(trace['ui_display'],'unobserved')
                self.assertNotIn('fixture',json.dumps(trace))
                self.assertLess(len(wire),4096)
                self.assertEqual(result['send_phase'],'not_sent' if fault else 'confirmed')
                self.assertEqual(len(sent),0 if fault else 1)
                if delay:
                    self.assertGreaterEqual(trace['elapsed_us']-trace['stages_us'][last],14000)
                if fault=='native_slow':
                    self.assertIn('selection_verified',trace['stages_us'])
                    self.assertNotIn('approval_callback_path',trace['stages_us'])
                if not fault:
                    trace['elapsed_us']+=1
                    forged=json.dumps(data,sort_keys=True,separators=(',',':')).encode()+b'\n'
                    self.assertNotIn('fields',interpret(raw,forged))

    def test_signalled_poll_and_affirmative_final_guard_are_distinct(self):
        for point,last,count in [('poll','native_poll_guard',0),('final','native_final_guard',0),
                                 ('healthy','publication_guard',1)]:
            with self.subTest(point=point):
                result,sent=self.run_case(fault='signalled_'+point,lease=True)
                trace=json.loads(self.journal_receipt[1])['timing']
                self.assertEqual(trace['terminal_stage'],last)
                self.assertEqual(trace['native_us']['signalled'],1)
                self.assertEqual(trace['ui_display'],'unobserved')
                self.assertEqual('native_final_guard' in trace['stages_us'],point!='poll')
                self.assertEqual((len(sent),result['send_phase']),(count,'confirmed' if count else 'not_sent'))

    def test_original_timeout_source_is_private_and_bounded(self):
        for fault,source in [('codesign_timeout','codesign'),('peer_timeout','peer')]:
            with self.subTest(fault=fault):
                result,sent=self.run_case(fault=fault,lease=True)
                self.assertEqual((sent,result['reason']),([], 'component_deadline'))
                _,wire=self.journal_receipt
                self.assertNotIn(b'fixture',wire)
                timing=json.loads(wire)['timing']
                self.assertEqual(timing['source_error'],[source,'TimeoutExpired'])
                self.assertIsNone(timing['native_us'])
                self.assertIn('image' if source=='codesign' else 'peer',timing['parts_us'])
        result,sent=self.run_case(lease=True)
        self.assertEqual((result['send_phase'],len(sent)),('confirmed',1))
        parts=json.loads(self.journal_receipt[1])['timing']['parts_us']
        self.assertEqual(parts['before'][0],parts['after'][0])
        self.assertEqual(parts['console'][0],parts['before'][0]+1)

    def test_one_frame_on_native_callback_and_same_recovery_lock(self):
        for lease in (False,True):
            r,sent=self.run_case(fault='duplicate',lease=lease)
            self.assertEqual(sent,[cc._FRAME])
            self.assertEqual(r,{'status':'observed','send_phase':'confirmed',
                                'fields':{'launcher_component':GOOD.decode().strip()}})

    def test_detached_candidate_and_failed_invalidation_are_never_results(self):
        self.run_case(lease=True)
        healthy_raw,healthy_receipt=self.journal_receipt
        for fault in ('swapped','swapped_no_invalidation','swapped_torn_invalidation'):
            with self.subTest(fault=fault):
                r,sent=self.run_case(fault=fault,lease=True)
                self.assertEqual(sent,[cc._FRAME])
                self.assertEqual(r,dict(status='unconfirmed',reason='component_audit_detached',
                                        send_phase='committed_unconfirmed'))
                detached_raw,failure_receipt=self.journal_receipt
                self.assertNotIn('fields',interpret(detached_raw,healthy_receipt))
                self.assertNotIn('fields',interpret(healthy_raw,failure_receipt))
        r,sent=self.run_case(fault='candidate_sync_error',lease=True)
        self.assertEqual(sent,[cc._FRAME])
        self.assertEqual(r,dict(status='unconfirmed',reason='component_audit_unverified',
                                send_phase='committed_unconfirmed'))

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

    def test_cli_original_source_boundaries_and_query_count(self):
        for fault in ('source_ok','source_truncated','source_stderr','source_extra_lf'):
            with self.subTest(fault=fault):
                r,sent=self.run_case(fault=fault,lease=True)
                self.assertEqual(sent,[cc._FRAME])
                self.assertEqual('fields' in r,fault=='source_ok')
                self.assertEqual(r['send_phase'],'confirmed' if fault=='source_ok' else 'committed_unconfirmed')

    def test_cli_sigint_after_temp_sync_discards_success(self):
        r,sent=self.run_case(fault='sigint_before_link',lease=True)
        self.assertEqual(sent,[cc._FRAME])
        self.assertEqual(r,dict(status='unconfirmed',send_phase='committed_unconfirmed',reason='component_cancelled'))

    def test_exact_current_user_line_first_and_last(self):
        for side in ('first','last'):
            for error in ('truncated','stderr','exit'):
                with self.subTest(side=side,error=error):
                    r,sent=self.run_case(fault=f'source_{side}_{error}',lease=True)
                    self.assertEqual(sent,[cc._FRAME])
                    self.assertEqual(r,dict(status='unconfirmed',send_phase='committed_unconfirmed',
                                            reason='component_wrong_user'))

    def test_sigint_at_temp_creation_and_failure_sync(self):
        for fault,wire,reason in [('sigint_before_create',None,'component_cancelled'),
                                  ('sigint_failure_sync',reply(GOOD,51),'component_wrong_user')]:
            with self.subTest(fault=fault):
                r,sent=self.run_case(fault=fault,wire=wire,lease=True)
                early=fault=='sigint_before_create'
                self.assertEqual(sent,[] if early else [cc._FRAME])
                self.assertEqual(r,dict(status='unconfirmed',send_phase='not_sent' if early else 'committed_unconfirmed',reason=reason))
        r,sent=self.run_case(fault='sigint_unsent_failure_sync',lease=True)
        self.assertEqual(sent,[])
        self.assertEqual(r,dict(status='unconfirmed',send_phase='not_sent',reason='component_deadline'))

    def test_process_sigint_after_registration_before_fd_handoff(self):
        for fault,wire,reason in [('sigint_fd_success',None,'component_cancelled'),
                                  ('sigint_fd_failure',reply(GOOD,51),'component_cancelled')]:
            with self.subTest(fault=fault):
                r,sent=self.run_case(fault=fault,wire=wire,lease=True)
                self.assertEqual(sent,[])
                self.assertEqual(r,dict(status='unconfirmed',send_phase='not_sent',reason=reason))

    def test_process_sigint_during_descriptor_only_publication(self):
        for fault,wire,reason in [('sigint_bg_received',None,'component_cancelled'),
                                  ('sigint_bg_failure',reply(GOOD,51),'component_wrong_user')]:
            r,sent=self.run_case(fault=fault,wire=wire,lease=True)
            self.assertEqual(sent,[cc._FRAME])
            self.assertEqual(r,dict(status='unconfirmed',send_phase='committed_unconfirmed',reason=reason))

    def test_interrupt_before_terminal_append_never_duplicates_or_publishes_candidate(self):
        for fault,wire,reason in [('sigint_success_append',None,'component_cancelled'),
                                  ('sigint_failure_append',reply(GOOD,51),'component_wrong_user')]:
            r,sent=self.run_case(fault=fault,wire=wire,lease=True)
            self.assertEqual(sent,[cc._FRAME])
            self.assertEqual(r,dict(status='unconfirmed',send_phase='committed_unconfirmed',reason=reason))

    def test_listener_deadline_or_peer_change(self):
        for fault,phase,reason,n in [('pre_listener_timeout','not_sent','component_deadline',0),
                                     ('post_listener_timeout','committed_unconfirmed','component_deadline',1),
                                     ('peer_changed','committed_unconfirmed','guest_selection_peer_changed',1)]:
            r,sent=self.run_case(fault=fault,lease=True)
            self.assertEqual((r['send_phase'],r['reason'],len(sent)),(phase,reason,n))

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
