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
        lines = ["The APPIUM_HOME environment variable: /home",
                 "Attempting to load driver uiautomator2...",
                 "Requiring driver at /driver/build/lib/index.js",
                 "AndroidUiautomator2Driver has been successfully loaded in 0.287s",
                 "- uiautomator2@8.7.3 (automationName 'UiAutomator2')"]
        def check(items):
            require_loaded_driver("\n".join("[Appium] " + line for line in items), Path("/home"), Path("/driver"))
        check(lines)
        for index in range(len(lines)):
            with self.subTest(index=index), self.assertRaises(RuntimeMismatch):
                check(lines[:index] + lines[index+1:])

    def test_late_registration_delayed_inventory_and_failed_load(self):
        for mode in ('registration','delayed','failed','wrong'):
            with self.subTest(mode=mode), TemporaryDirectory() as tmp, ExitStack() as stack:
                root=Path(tmp).resolve(); out=root/'run'
                m=ManagedAppium(root,root,root,out,root,root,startup_seconds=1)
                mod='workbench.driver_runtime.'
                for fn in ('verify_code','verify_toolchain','record_start','listener_owned'):
                    stack.enter_context(patch(mod+fn,return_value=True))
                proc=MagicMock(pid=17); proc.poll.return_value=None
                def register(*_,stdout,**kw):
                    self.reg=stack.enter_context(os.fdopen(os.dup(stdout.fileno()),'wb',buffering=0))
                lines=[f'The APPIUM_HOME environment variable: {out}/appium-home',
                       'Attempting to load driver uiautomator2...',f'Requiring driver at {root}/build/lib/index.js',
                       'AndroidUiautomator2Driver has been successfully loaded in 0.287s',
                       "- uiautomator2@8.7.3 (automationName 'UiAutomator2')"]
                def emit(stream,lines):
                    stream.write(''.join('[Appium] '+s+'\n' for s in lines).encode());stream.flush()
                def spawn(*_,stdout,**kw):
                    self.server=stdout
                    if mode=='registration': emit(self.reg,lines)
                    elif mode=='failed': emit(stdout,lines[:3]+["Could not load driver 'uiautomator2'",
                                                        'Requiring driver at /other',*lines[3:]])
                    elif mode=='wrong': emit(stdout,lines[:2]+['Requiring driver at /other']+lines[3:])
                    else: emit(stdout,lines[:-1])
                    return proc
                stack.enter_context(patch(mod+'subprocess.run',side_effect=register))
                stack.enter_context(patch(mod+'subprocess.Popen',side_effect=spawn))
                opener=stack.enter_context(patch(mod+'build_opener')).return_value
                opener.open.return_value.__enter__.return_value.read.return_value=b'{"value":{"ready":true,"build":{"version":"3.9.0"}}}'
                ticks=[0.]
                def sleep(_):
                    ticks[0]+=.25
                    if mode=='delayed': emit(self.server,lines[-1:])
                stack.enter_context(patch(mod+'time.sleep',side_effect=sleep))
                stack.enter_context(patch(mod+'time.monotonic',side_effect=lambda:ticks[0]))
                if mode=='delayed':
                    with m: self.assertEqual(opener.open.call_count,2)
                else:
                    reason={'registration':'missing_home','failed':'load_failed','wrong':'source_conflict'}[mode]
                    with self.assertRaisesRegex(RuntimeMismatch,reason): m.__enter__()
                    self.assertEqual(opener.open.call_count,4 if mode=='registration' else 1)
                proc.terminate.assert_called_once()
