"""Child frame adversaries on an inherited local socket; no ADB or SDK."""
from pathlib import Path
import subprocess
import sys
import time
import threading
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from workbench import appium_build_reader as reader


CHILD = """
import hashlib,json,sys
options,tid,script=json.loads(input())
port=options['appium:adbPort']
assert options=={'appium:adbPort':40123,'appium:remoteAdbHost':'127.0.0.1','appium:suppressKillServer':True}
mode=sys.argv[1]
request=['-H','127.0.0.1','-P',str(port),'-t',tid,'shell',script]
if mode=='port':request[3]='5037'
if mode=='selector':request[4]='-s'
if mode=='transport':request[5]=str(int(tid)-1)
if mode=='query':request[7]+='?'
print(json.dumps(request),flush=True)
if mode not in ('healthy','digest','extra'):sys.exit()
raw=json.loads(input())
print(json.dumps(hashlib.sha256(raw.encode()).hexdigest() if mode!='digest' else ''),flush=True)
if mode=='extra':print('[]',flush=True)
"""


class ReaderTests(unittest.TestCase):
    def test_hash_budget_under_real_claim(self):
        from workbench.device_lease import DeviceLease
        runtime=SimpleNamespace(runtime=Path('/fixture'),node='fixture',candidate='fixture')
        for budget in (-.006,.04):
            with self.subTest(budget=budget),tempfile.TemporaryDirectory() as tmp:
                lease=DeviceLease('fixture',tmp)
                lease.__enter__()
                started=threading.Event()
                stop=threading.Event()
                released=threading.Event()
                def slow(*paths):
                    started.set()
                    stop.wait(.22)
                def release():
                    if started.wait(.4):
                        lease.release()
                        released.set()
                worker=threading.Thread(target=release)
                with patch('workbench.driver_runtime.verify_code',side_effect=slow) as verify,patch.object(
                        subprocess,'Popen') as launch:
                    execute=Mock()
                    try:
                        if budget>0:worker.start()
                        with lease.verification_claim('test','a'*64,time.monotonic()+2,time.monotonic):
                            start=time.monotonic()
                            with self.assertRaisesRegex(ValueError,'guest_read_deadline'):
                                reader.read(runtime,('127.0.0.1',40123),7,'fixed',start+budget,execute)
                        if budget>0:self.assertTrue(released.wait(.07))
                        self.assertLess(time.monotonic()-start,.15)
                        self.assertEqual(verify.call_count,int(budget>0))
                        launch.assert_not_called()
                        execute.assert_not_called()
                    finally:
                        stop.set()
                        if budget>0:worker.join(1)
                        lease.release()

    def test_scoped_request_and_reply(self):
        spawn=subprocess.Popen
        runtime=SimpleNamespace(runtime=Path('/fixture'),node='fixture',candidate='fixture')
        for mode in ('healthy','port','selector','transport','query','digest','extra'):
            children=[]
            def launch(argv,**kw):
                self.assertEqual(argv[:3],['/usr/bin/sandbox-exec','-p',reader._POLICY])
                self.assertEqual(kw['stdin'],kw['stdout'])
                self.assertTrue(kw['close_fds'])
                child=spawn([sys.executable,'-I','-c',CHILD,mode],**kw)
                children.append(child)
                return child
            execute=Mock(return_value=('builds',b'synthetic\n'))
            with self.subTest(mode=mode),patch('workbench.driver_runtime.verify_code'),patch.object(
                    subprocess,'Popen',side_effect=launch):
                def run():
                    return reader.read(runtime,('127.0.0.1',40123),2**64-1,'fixed',time.monotonic()+5,execute)
                if mode=='healthy':
                    self.assertEqual(run(),'builds')
                else:
                    with self.assertRaisesRegex(ValueError,'driver_reader_'):
                        run()
                self.assertEqual(execute.call_count,int(mode in ('healthy','digest','extra')))
                self.assertEqual(len(children),1)
                self.assertIsNotNone(children[0].poll())

    def test_no_shared_or_external_listener(self):
        with patch.object(subprocess,'Popen') as launch:
            for endpoint in (('127.0.0.1',5037),('0.0.0.0',40123),('127.0.0.1',True)):
                with self.assertRaisesRegex(ValueError,'driver_reader_binding'):
                    reader.read(None,endpoint,7,'fixed',time.monotonic()+5,self.fail)
            launch.assert_not_called()
