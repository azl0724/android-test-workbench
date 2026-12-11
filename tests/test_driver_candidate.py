"""No-device checks for the isolated driver candidate builder and profile."""
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("policy_builder", ROOT / "scripts/prepare_policy_driver.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class CandidateTests(unittest.TestCase):
    def test_route_a_pinned_typescript_has_no_blanket_cleanup(self):
        name='lib/uiautomator2-server/core.ts'
        raw=(ROOT/'references/appium-uiautomator2-driver'/name).read_bytes()
        self.assertEqual(builder.digest(raw),builder.CORE_INPUTS[name])
        core=builder.guarded_core(name,raw.decode())
        for forbidden in ('this.adb.forceStop(', 'this.adb.killProcessesByName(', 'axios.delete('):
            self.assertNotIn(forbidden,core)
        self.assertIn("route_a_guest_start_claim_unavailable",core)
        self.assertIn("await finishOwned(this)",core)
        self.assertIn("await startOwned(this, caps)",core)
        self.assertNotIn("this.adb.createSubProcess(",core)
        self.assertNotIn("this.instrumentationProcess.stop(",core)

    @unittest.skipUnless(shutil.which("node"),"Node required")
    def test_instance_only_adapter(self):
        subprocess.run(['node','tests/owned_peer_cases.mjs'],cwd=ROOT,check=True,timeout=10)

    def test_detached_exact_core(self):
        import os
        runtime=os.getenv("WB_HOST_DRIVER_RUNTIME")
        if not runtime:self.skipTest("pinned local runtime required")
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp)/'candidate'
            manifest=builder.build(Path(runtime)/'node_modules/appium-uiautomator2-driver',dest,route_a=True)
            self.assertEqual(manifest['admission'],'not_granted')
            core=(dest/'build/lib/uiautomator2-server/core.js').read_text()
            for forbidden in ('this.adb.forceStop(', 'this.adb.killProcessesByName(', 'axios.delete(',
                              'this.adb.createSubProcess(', 'this.instrumentationProcess.stop('):
                self.assertNotIn(forbidden,core)
            subprocess.run(['node','tests/owned_peer_cases.mjs',str(dest)],cwd=ROOT,check=True,timeout=20)

    def test_unrecognized_source_never_creates_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, output = Path(tmp) / "source", Path(tmp) / "candidate"
            source.mkdir()
            (source / "package.json").write_text(json.dumps(dict(name="appium-uiautomator2-driver", version="9.0.0")))
            with self.assertRaisesRegex(ValueError, "identity"):
                builder.build(source, output)
            self.assertFalse(output.exists())

    def test_modified_input_never_creates_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, output = Path(tmp) / "source", Path(tmp) / "candidate"
            (source / "lib").mkdir(parents=True)
            (source / "package.json").write_text(json.dumps(dict(name="appium-uiautomator2-driver", version="8.7.3")))
            (source / "lib/constraints.ts").write_text("changed")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                builder.build(source, output)
            self.assertFalse(output.exists())

    def test_existing_output_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / "candidate"; destination.mkdir()
            marker = destination / "keep"; marker.write_text("original")
            with self.assertRaisesRegex(ValueError, "new destination"):
                builder.build(Path(tmp) / "source", destination)
            self.assertEqual(marker.read_text(), "original")

    def test_patch_requires_unique_anchor(self):
        for source in ("missing", "needle needle"):
            with self.assertRaises(ValueError):
                builder.replace_once(source, "needle", "new")

    @unittest.skipUnless(shutil.which("node"), "Node required for candidate capability contract")
    def test_candidate_caps_are_closed_and_typed(self):
        code = """
import assert from 'node:assert/strict';
import {validatePolicyCaps} from './scripts/policy_caps.mjs';
const caps = {
 platformName:'Android', 'appium:automationName':'UiAutomator2', 'appium:preservePlatformPolicy':true,
 'appium:noReset':true, 'appium:autoLaunch':false, 'appium:skipDeviceInitialization':true,
 'appium:skipUnlock':true, 'appium:skipLogcatCapture':true, 'appium:disableWindowAnimation':false,
 'appium:skipServerInstallation':true,
 'appium:disableSuppressAccessibilityService':true,
 'appium:autoGrantPermissions':false, 'appium:fullReset':false, 'appium:shouldTerminateApp':false,
 'appium:udid':'FIXTURE', 'appium:appPackage':'com.example.fixture', 'appium:appActivity':'.MainActivity'
};
assert.deepEqual(validatePolicyCaps({alwaysMatch:caps}),caps);
const processed = {alwaysMatch:caps};
assert.deepEqual(validatePolicyCaps(processed, processed, processed),caps);
assert.equal(validatePolicyCaps({alwaysMatch:{...caps,'appium:app':'/fixture.apk'}})['appium:app'],'/fixture.apk');
assert.equal(validatePolicyCaps({alwaysMatch:{...caps,'appium:disableSuppressAccessibilityService':false}})['appium:disableSuppressAccessibilityService'],false);
assert.throws(()=>validatePolicyCaps({alwaysMatch:{...caps,'appium:disableSuppressAccessibilityService':'false'}}), /policy_profile/);
assert.throws(()=>validatePolicyCaps({alwaysMatch:{...caps,'appium:app':'https://example.invalid/app.apk'}}), /policy_profile/);
for (const key of Object.keys(caps)) {
 const missing={...caps}; delete missing[key];
 assert.throws(()=>validatePolicyCaps({alwaysMatch:missing}), /policy_profile/);
}
for (const [key,value] of [['appium:fullReset',true],['appium:gpsEnabled',true],
 ['appium:hideKeyboard',false],['appium:mockLocationApp','com.example.fixture'],
 ['appium:ignoreHiddenApiPolicyError',true],['appium:options',{}],['appium:noReset','true'],
 ['appium:systemPort',1.1],['appium:systemPort',65536]]) {
 assert.throws(()=>validatePolicyCaps({alwaysMatch:{...caps,[key]:value}}), /policy_profile/);
}
assert.throws(()=>validatePolicyCaps({alwaysMatch:caps,firstMatch:[{'appium:fullReset':true}]}), /policy_profile/);
assert.throws(()=>validatePolicyCaps({alwaysMatch:caps},{alwaysMatch:caps}), /policy_profile/);
console.log('candidate capability contract passed');
"""
        result = subprocess.run([shutil.which("node"), "--input-type=module", "-e", code],
                                cwd=ROOT, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(shutil.which('node'), 'Node required')
    def test_actual_python_caps_cross_candidate_js_boundary(self):
        from workbench.ui_profile import policy_capabilities
        caps=policy_capabilities('SYNTHETIC','fixture.app','.Main',8297)
        code="""
import assert from 'node:assert/strict';
import {validatePolicyCaps} from './scripts/policy_caps.mjs';
const caps=JSON.parse(process.argv[1]);
assert.deepEqual(validatePolicyCaps({alwaysMatch:caps,firstMatch:[{}]}),caps);
for (const value of [undefined,false,'true',1,null]) {
 const other={...caps,'appium:skipServerInstallation':value};
 if(value===undefined)delete other['appium:skipServerInstallation'];
 assert.throws(()=>validatePolicyCaps({alwaysMatch:other}),/policy_profile/);
}
"""
        result=subprocess.run([shutil.which('node'),'--input-type=module','-e',code,json.dumps(caps)],
                              cwd=ROOT,capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
