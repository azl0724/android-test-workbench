from pathlib import Path
import unittest
import os
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch
from contextlib import ExitStack
from workbench.driver_runtime import ManagedAppium
from workbench.driver_runtime import RuntimeMismatch, require_loaded_driver


class RuntimeEvidenceTests(unittest.TestCase):
    def test_loaded_and_each_missing_fact(self):
        lines = ["Welcome to Appium v3.9.0", "The APPIUM_HOME environment variable: /home",
                 "Attempting to load driver uiautomator2...",
                 "Requiring driver at /driver/build/lib/index.js",
                 "AndroidUiautomator2Driver has been successfully loaded in 0.287s",
                 "- uiautomator2@8.7.3 (automationName 'UiAutomator2')"]
        def check(items):
            require_loaded_driver("\n".join("[Appium] " + line for line in items), Path("/home"), Path("/driver"))
        check(lines)
        for boundary in range(1,len(lines)+1):
            with self.assertRaises(RuntimeMismatch):
                check(lines[:boundary]+[lines[0]]+lines[boundary:])
        with self.assertRaises(RuntimeMismatch):
            check([lines[0],*lines[2:],lines[1]])
        with self.assertRaises(RuntimeMismatch):
            check(lines[:-1]+['Received SIGTERM - shutting down',lines[-1]])
        for index in range(len(lines)):
            with self.subTest(index=index), self.assertRaises(RuntimeMismatch):
                check(lines[:index] + lines[index+1:])

    def test_late_registration_delayed_inventory_and_failed_load(self):
        for mode in ('registration','delayed','failed','wrong','owner-deadline','http-deadline'):
            with self.subTest(mode=mode), TemporaryDirectory() as tmp, ExitStack() as stack:
                root=Path(tmp).resolve(); out=root/'run'
                m=ManagedAppium(root,root,root,out,root,root,startup_seconds=1)
                mod='workbench.driver_runtime.'
                for fn in ('verify_code','verify_toolchain','record_start'):
                    stack.enter_context(patch(mod+fn,return_value=True))
                proc=MagicMock(pid=17); proc.poll.return_value=None
                def register(*_,stdout,**kw):
                    self.reg=stack.enter_context(os.fdopen(os.dup(stdout.fileno()),'wb',buffering=0))
                lines=['Welcome to Appium v3.9.0',f'The APPIUM_HOME environment variable: {out}/appium-home',
                       'Attempting to load driver uiautomator2...',f'Requiring driver at {root}/build/lib/index.js',
                       'AndroidUiautomator2Driver has been successfully loaded in 0.287s',
                       "- uiautomator2@8.7.3 (automationName 'UiAutomator2')"]
                def emit(stream,lines):
                    stream.write(''.join('[Appium] '+s+'\n' for s in lines).encode());stream.flush()
                def spawn(*_,stdout,**kw):
                    self.server=stdout
                    if mode=='registration': emit(self.reg,lines)
                    elif mode=='failed': emit(stdout,lines[:4]+["Could not load driver 'uiautomator2'",
                                                        'Requiring driver at /other',*lines[4:]])
                    elif mode=='wrong': emit(stdout,lines[:3]+['Requiring driver at /other']+lines[4:])
                    else: emit(stdout,lines[:-1])
                    return proc
                stack.enter_context(patch(mod+'subprocess.run',side_effect=register))
                stack.enter_context(patch(mod+'subprocess.Popen',side_effect=spawn))
                opener=stack.enter_context(patch(mod+'build_opener')).return_value
                body=b'{"value":{"ready":true,"build":{"version":"3.9.0"}}}'
                resp=opener.open.return_value.__enter__.return_value
                resp.read1.side_effect=[body,b'']*10
                resp.read.return_value=body  # Same response for parent-version controls.
                ticks=[0.]
                def owner(*_,timeout=None):
                    if timeout is not None:self.assertLessEqual(timeout,1-ticks[0])
                    if mode=='owner-deadline': ticks[0]=1.
                    return True
                stack.enter_context(patch(mod+'listener_owned',side_effect=owner))
                if mode=='http-deadline':
                    def open_slow(*_,timeout):
                        self.assertLessEqual(timeout,1-ticks[0]);ticks[0]=1.
                        return opener.open.return_value
                    opener.open.side_effect=open_slow
                def sleep(_):
                    ticks[0]+=.25
                    if mode=='delayed': emit(self.server,lines[-1:])
                stack.enter_context(patch(mod+'time.sleep',side_effect=sleep))
                stack.enter_context(patch(mod+'time.monotonic',side_effect=lambda:ticks[0]))
                if mode=='delayed':
                    with m: self.assertEqual(opener.open.call_count,2)
                elif mode.endswith('-deadline'):
                    with self.assertRaisesRegex(RuntimeMismatch,'startup_timeout'): m.__enter__()
                    self.assertEqual(opener.open.call_count,int(mode=='http-deadline'))
                    opener.open.return_value.__enter__.return_value.read.assert_not_called()
                    opener.open.return_value.__enter__.return_value.read1.assert_not_called()
                else:
                    reason={'registration':'missing_home','failed':'load_failed','wrong':'source_conflict'}[mode]
                    with self.assertRaisesRegex(RuntimeMismatch,reason): m.__enter__()
                    self.assertEqual(opener.open.call_count,4 if mode=='registration' else 1)
                proc.terminate.assert_called_once()
