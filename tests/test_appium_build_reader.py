"""Child frame adversaries on an inherited local socket; no ADB or SDK."""
from pathlib import Path
import subprocess
import sys
import time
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
            with self.subTest(mode=mode),patch.object(reader,'verify_code'),patch.object(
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
