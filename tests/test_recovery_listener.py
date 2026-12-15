import os
import subprocess
import time
import unittest
from unittest.mock import patch

from workbench.recovery_listener import _listener, automation_listener_snapshot


class ListenerTests(unittest.TestCase):
    def test_process_observation_does_not_contact_service_or_infer_owner(self):
        import select
        from unittest.mock import MagicMock
        from workbench.recovery_listener import automation_process_snapshot
        if not hasattr(select,'kqueue'):self.skipTest('Darwin host observation')
        owner=('loopback_visible',(42,os.getuid(),b'7'))
        for change,expected in ((False,'observed'),(True,'changed_or_late')):
            events=MagicMock();events.control.side_effect=[[],[1] if change else []]
            samples=[subprocess.CompletedProcess([],0,line,b'') for line in
                     (b'Mon Jan  1 00:00:00 2024\n',
                      b'node /test/node_modules/.bin/appium --private-value secret\n')]
            with patch('workbench.recovery_listener.sys.platform','darwin'),patch(
                    'workbench.recovery_listener._listener',return_value=owner),patch(
                    'select.kqueue',return_value=events),patch(
                    'workbench.recovery_listener._process_image',return_value='/test/bin/node'),patch(
                    'workbench.recovery_listener.subprocess.run',side_effect=samples) as ps:
                got=automation_process_snapshot()
                self.assertEqual(got['status'],expected)
                self.assertNotIn('secret',str(got))
                self.assertTrue(all(c.args[0][:4]==['/bin/ps','-ww','-p','42'] for c in ps.call_args_list))
                if not change:
                    self.assertEqual(got['task_owner'],'unknown')
                    self.assertEqual(got['appium_evidence'],'entry_position_in_ps')

    def test_process_cli_requires_valid_time_and_separates_image_from_arguments(self):
        import io,json,tempfile
        from contextlib import redirect_stderr
        from pathlib import Path
        from unittest.mock import MagicMock
        from workbench.cli import main
        from workbench.device_lease import DeviceLease
        from workbench.reader_config import SCOPE
        valid=b'Mon Jan  1 00:00:00 2024\n'
        entry=b'node /fixture/node_modules/.bin/appium\n'
        for stamp,image,args,want in (
            (valid.rstrip(b'\n')+b'    \n','/fixture/bin/node',entry,'entry_position_in_ps'),
            (valid,'/fixture/bin/node',b'node other.js --example /fixture/node_modules/.bin/appium\n','argument_mention'),
            (valid,'/fixture/bin/node',b'node other.js\n/fixture/node_modules/.bin/appium\n',None),
            (valid,'/fixture/bin/node',b' \t\n',None),
            (valid,None,entry,'argument_mention'),(valid,'/bin/other',entry,'argument_mention'),
            (b'  \n',None,entry,None),(b'invalid\n',None,entry,None),
            (valid+b'\n',None,entry,None),(valid.replace(b'Mon',b'Tue'),None,entry,None),
            (valid,'blocked_worker',entry,None)):
            with self.subTest(stamp=stamp,want=want),tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,HOME=tmp):
                lease=DeviceLease('fixture')
                with lease:pass
                cfg=Path(tmp)/'cfg';cfg.write_text(json.dumps(dict(SCOPE,serial='fixture',sdk=tmp)));cfg.chmod(0o600)
                kq=MagicMock();kq.control.side_effect=[[],[]]
                obs='workbench.recovery_listener.'
                from workbench.recovery_listener import _process_image
                import fcntl
                popen=subprocess.Popen
                children=[]
                def slow_worker(argv,**kw):
                    # Real subprocess outlives the deadline unless the parent kills it.
                    self.assertTrue(kw['close_fds'])
                    lock=next(lease.directory.glob('*.lock'))
                    code="""import sys,fcntl,time
with open(sys.argv[1],'rb') as lock:
    try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:open(sys.argv[2],'xb').close()
time.sleep(30)
"""
                    child=popen([*argv[:3],'-c',code,str(lock),str(Path(tmp)/'busy')],**kw)
                    children.append(child)
                    return child
                start=time.monotonic()
                with patch(obs+'sys.platform','darwin'),patch(obs+'_listener',return_value=('loopback_visible',(42,0,b'7'))),patch(
                        obs+'_process_image',side_effect=_process_image if image=='blocked_worker' else lambda *_:image),patch(
                        obs+'subprocess.Popen',side_effect=slow_worker),patch('select.kqueue',create=True,return_value=kq),patch(
                        'select.kevent',create=True),patch('select.KQ_FILTER_PROC',0,create=True),patch(
                        'select.KQ_EV_ADD',1,create=True),patch('select.KQ_NOTE_EXEC',2,create=True),patch(
                        'select.KQ_NOTE_EXIT',4,create=True),patch('workbench.lease_recovery.host_reader_snapshot'),patch(
                        'workbench.lease_recovery.automation_listener_snapshot',return_value='not_sampled'),patch(
                        obs+'subprocess.run',side_effect=[subprocess.CompletedProcess([],0,x,b'') for x in (stamp,args)]),redirect_stderr(io.StringIO()):
                    from workbench import lease_recovery
                    lease_recovery.host_reader_snapshot.return_value={}
                    self.assertEqual(main(['inspect-quarantine','--guest-read-config',str(cfg),'--observe-automation-process']),2)
                if image=='blocked_worker':
                    self.assertGreaterEqual(time.monotonic()-start,3.9)
                    self.assertLess(time.monotonic()-start,6)
                    self.assertTrue((Path(tmp)/'busy').exists())
                    self.assertEqual(len(children),1)
                    self.assertLess(children[0].wait(timeout=2),0)
                    with next(lease.directory.glob('*.lock')).open('rb') as free:
                        fcntl.flock(free,fcntl.LOCK_EX|fcntl.LOCK_NB)
                rec=json.loads(next(lease.directory.glob('*.reconcile.*')).read_bytes())['current']['automation_process']
                if want:
                    self.assertEqual((rec['appium_evidence'],rec['process_image'],rec['task_owner']),(want,image,'unknown'))
                    self.assertEqual(rec['start_utc'],'2024-01-01T00:00:00+00:00')
                else:self.assertEqual(rec['status'],'unobserved')

    def test_late_positive_and_negative_results_are_timeout(self):
        row=f'p123\nu{os.getuid()}\nf7\nn127.0.0.1:5037\n'.encode()
        for rc,out in ((0,row),(1,b'')):
            with patch('workbench.recovery_listener.time.monotonic',side_effect=[10,11]), \
                    patch('workbench.recovery_listener.subprocess.run',
                          return_value=subprocess.CompletedProcess([],rc,out,b'')):
                self.assertEqual(_listener(11),('timeout',None))

    def test_each_descriptor_requires_its_own_address(self):
        header=f'p123\nu{os.getuid()}\n'.encode()
        valid=b'f7\nn127.0.0.1:5037\n'
        for rows in (b'f6\n'+valid,valid+b'f8\n',b'f6\n'+header+valid):
            with patch('workbench.recovery_listener.subprocess.run',
                    return_value=subprocess.CompletedProcess([],0,header+rows,b'')):
                self.assertEqual(_listener(time.monotonic()+1),('incomplete',None))

    def test_empty_process_group_and_truncated_tail(self):
        group=f'p123\nu{os.getuid()}\n'.encode()
        good=group+b'f7\nn127.0.0.1:5037\n'
        for raw in (group+good,good+group,good+b'p456\n',good[:-1],good+b'?'):
            with patch('workbench.recovery_listener.subprocess.run',
                       return_value=subprocess.CompletedProcess([],0,raw,b'')):
                self.assertEqual(_listener(time.monotonic()+1),('incomplete',None))

    def test_default_automation_endpoint_is_passive_and_scoped(self):
        row=f'p123\nu{os.getuid()}\nf7\nn127.0.0.1:4723\n'.encode()
        for result,want in [
            ((0,row,b''),'loopback_visible'),
            ((1,b'',b''),'not_visible'),
            ((0,row.replace(b'127.0.0.1',b'*'),b''),'visible_unattributed'),
            ((1,b'',b'permission denied'),'incomplete')
        ]:
            with self.subTest(want=want), patch('workbench.recovery_listener.sys.platform','darwin'), \
                    patch('workbench.recovery_listener.subprocess.run',return_value=
                          subprocess.CompletedProcess([], *result)) as called:
                self.assertEqual(automation_listener_snapshot(),want)
                args=called.call_args.args[0]
                self.assertEqual(args[0],'/usr/sbin/lsof')
                self.assertIn('-i4TCP:4723',args)
                self.assertIn('-sTCP:LISTEN',args)

    def test_lsof_visibility_not_equivalent_to_forward_or_device_ownership(self):
        row=f'p123\nu{os.getuid()}\nf7\nn127.0.0.1:5037\n'.encode()
        for rc,out,err,want in [(0,row,b'','loopback_visible'),
                                (0,row.replace(b'127.0.0.1',b'*'),b'','visible_unattributed'),
                                (0,row*2,b'','incomplete'),(1,b'',b'','not_visible'),
                                (1,b'',b'denied','incomplete'),(2,b'',b'','unreadable')]:
            with self.subTest(result=want),patch('workbench.recovery_listener.subprocess.run',
                    return_value=subprocess.CompletedProcess([],rc,out,err)):
                status,identity=_listener(time.monotonic()+1)
                self.assertEqual(status,want)
                self.assertEqual(identity is not None,want=='loopback_visible')
