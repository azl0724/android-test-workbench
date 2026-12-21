"""Build a synthetic npm tree in a private temporary directory. No device."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import overlay
from overlay import CACHE, ENTRY, HERE, MARKER, NAME, PACKAGES, POLICY, SERVER, prepare


# Model the two argument transformations in AndroidDriver / BaseDriver and
# the real session call shape. No copy of upstream or a private driver needed.
INDEX = """
export class AndroidUiautomator2Driver {
  static executeMethodMap = Object.freeze({'mobile: old': {command: 'old'}});
  execute = async (s, a) => {
    const key = s.trim().replace(/^mobile:\\s*/, 'mobile: ');
    const item = this.constructor.executeMethodMap[key];
    const arg = Array.isArray(a) ? a[0] : a;
    return await this[item.command](arg?.request_id);
  };
  old() { return 12; }
  isWebContext() { return !!this.web; }
  requireUiautomator2() { return this.server; }
  initUiAutomator2Server = async () => {
    const proxy = {
      server: '127.0.0.1', port: 8201, sessionId: null, didInstrumentationExit: false,
      async command(url, method, body) {
        this.pkg = body.capabilities.firstMatch[0].appPackage;
        this.sessionId = 'inner-1';
      },
      getUrlForProxy(path) {
        return 'http://' + this.server + ':' + this.port + '/session/' + this.sessionId + path;
      },
    };
    return this.server = {
      jwproxy: proxy, host: proxy.server, systemPort: proxy.port,
      cleanupAutomationLeftovers() { throw new Error('stock cleanup'); },
      startSession: async caps => {
        await this.server.cleanupAutomationLeftovers();
        if (this.rewritePackage) caps.appPackage = 'wrong.pkg';
        await proxy.command('/session', 'POST', {capabilities: {firstMatch: [caps], alwaysMatch: {}}});
      },
    };
  };
  async deleteSession() { this.deleted = true; }
}
export default AndroidUiautomator2Driver;
"""
CORE = """
import {SERVER_TEST_PACKAGE_ID} from './packages.js';
export const INSTRUMENTATION_TARGET = `${SERVER_TEST_PACKAGE_ID}/androidx.test.runner.AndroidJUnitRunner`;
// cleanupAutomationLeftovers  this.jwproxy.command(  firstMatch: [caps]
"""
SESSION = "// appPackage  skipServerInstallation  uiautomator2.startSession(capsWithSessionInfo) 6790"
CONSTS = """export const SERVER_PACKAGE_ID = 'io.appium.uiautomator2.server';
export const SERVER_TEST_PACKAGE_ID = `${SERVER_PACKAGE_ID}.test`;
"""


class OverlayTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=HERE)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home, self.target = self.root / "old", self.root / "new"
        self.pkg = self.home / "node_modules" / NAME
        (self.pkg / PACKAGES).parent.mkdir(parents=True)
        (self.home / CACHE).parent.mkdir(parents=True)
        (self.home / CACHE).write_text("not copied")
        (self.home / ".npmrc").write_text("not copied")
        meta = dict(name=NAME, version="8.7.3", type="module", main="./build/lib/index.js",
                    exports={".": {"import": "./build/lib/index.js"}},
                    appium=dict(mainClass="AndroidUiautomator2Driver", driverName="uiautomator2",
                                automationName="UiAutomator2"), peerDependencies=dict(appium="^3.0.0-rc.2"))
        (self.pkg / "package.json").write_text(json.dumps(meta))
        (self.pkg / ENTRY).write_text(INDEX)
        (self.pkg / PACKAGES).write_text(CONSTS)
        (self.pkg / PACKAGES.with_name("core.js")).write_text(CORE)
        (self.pkg / PACKAGES.with_name("session.js")).write_text(SESSION)

    def test_entry(self):
        entry = prepare(self.home, self.target)
        pkg = self.target / "node_modules" / NAME
        self.assertEqual((self.pkg / ENTRY).read_text(), INDEX)
        self.assertEqual((self.pkg / PACKAGES).read_text(), CONSTS)
        self.assertEqual(entry.with_name("index.original.js").read_text(), INDEX)
        self.assertIn(SERVER, (pkg / PACKAGES).read_text())
        self.assertFalse((self.target / ".npmrc").exists())
        manifest = json.loads((self.target / CACHE).read_text())
        self.assertEqual(manifest["drivers"]["uiautomator2"]["installPath"], str(pkg))
        self.assertEqual(manifest["schemaRev"], 4)
        script = shutil.copyfile(HERE / "test_driver.mjs", self.target / "test_driver.mjs")
        node = shutil.which("node")
        self.assertTrue(node, "Node.js required")
        result = subprocess.run([node, script], cwd=self.target, capture_output=True,
                                env={}, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, MARKER + "\n")

    def test_linked_approved_driver(self):
        external = self.root / "protected"
        self.pkg.rename(external)
        self.pkg.symlink_to(external)
        deps = self.root / "deps"
        deps.mkdir()
        (external / "node_modules").symlink_to(deps)
        with self.assertRaises(ValueError):
            prepare(self.home, self.target)
        with self.assertRaises(ValueError):
            prepare(self.home, self.target, driver=external / ENTRY)
        self.assertFalse(self.target.exists())
        entry = prepare(self.home, self.target, driver=external / ENTRY, dependency_roots=[deps])
        self.assertFalse(entry.samefile(external / ENTRY))
        self.assertEqual((external / ENTRY).read_text(), INDEX)
        self.assertTrue((self.target / "node_modules" / NAME / "node_modules").samefile(deps))

    def make_peer(self):
        peer = self.root / "approved" / "appium"
        (peer / "build/lib").mkdir(parents=True)
        meta = dict(name="appium", version="3.9.0", main="./build/lib/main.js")
        (peer / "package.json").write_text(json.dumps(meta))
        for file in ("build/lib/main.js", "driver.js", "support.js"):
            (peer / file).write_text("module.exports = 'approved';")
        return peer

    def test_explicit_appium_peer(self):
        peer = self.make_peer()
        deps = self.root / "driver_deps"
        deps.mkdir()
        (self.pkg / "node_modules").symlink_to(deps)
        subprocess.run([sys.executable, "-I", "-B", str(HERE / "overlay.py"), self.home,
                        self.target, "--appium-peer", peer, "--dependency-root", peer.parent,
                        "--dependency-root", deps], check=True, capture_output=True)
        link = self.target / "node_modules/appium"
        self.assertTrue(link.is_symlink() and link.samefile(peer))
        self.assertFalse((self.home / "node_modules/appium").exists())
        self.assertEqual(list(deps.iterdir()), [])
        test = "import driver from 'appium/driver.js'; if (driver !== 'approved') process.exit(1);"
        subprocess.run([shutil.which("node"), "--input-type=module", "-e", test],
                       cwd=self.target / "node_modules" / NAME / PACKAGES.parent,
                       env={}, check=True, capture_output=True)

    def test_peer_requires_real_approved_target(self):
        peer = self.make_peer()
        unrelated = self.root / "other"
        unrelated.mkdir()
        alias = unrelated / "appium"
        alias.symlink_to(peer)
        for allowed in ([], [unrelated]):
            with self.assertRaises(ValueError):
                prepare(self.home, self.target, appium_peer=alias, dependency_roots=allowed)
            self.assertFalse(self.target.exists())
        file = peer / "driver.js"
        file.rename(unrelated / "driver.js")
        file.symlink_to(unrelated / "driver.js")
        with self.assertRaises(ValueError):
            prepare(self.home, self.target, appium_peer=peer, dependency_roots=[peer.parent])
        self.assertFalse(self.target.exists())

    def test_wrong_or_shadowed_peer(self):
        peer = self.make_peer()
        source = peer / "package.json"
        meta = json.loads(source.read_text())
        for change in (dict(version="3.9.1"), dict(name="other"), dict(main="../external.js")):
            source.write_text(json.dumps(meta | change))
            with self.assertRaises(ValueError):
                prepare(self.home, self.target, appium_peer=peer, dependency_roots=[peer.parent])
            self.assertFalse(self.target.exists())
        source.write_text(json.dumps(meta))
        for directory in (self.home, self.pkg, self.pkg / ENTRY.parent):
            shadow = directory / "node_modules/appium"
            shadow.mkdir(parents=True)
            with self.assertRaises(ValueError):
                prepare(self.home, self.target, appium_peer=peer, dependency_roots=[peer.parent])
            self.assertFalse(self.target.exists())
            shadow.rmdir()

    def test_policy_is_opt_in_and_both_hashes_required(self):
        guard = self.pkg / POLICY
        guard.write_bytes(b"fixture-old")
        profile = self.root / "policy_caps.mjs"
        profile.write_bytes(b"fixture-new")
        prepare(self.home, self.target)
        self.assertEqual((self.target / "node_modules" / NAME / POLICY).read_bytes(), guard.read_bytes())
        output = self.root / "paired"
        # Use fixture hashes only in this test. Neither real file is needed.
        old = sha256(guard.read_bytes()).hexdigest()
        new = sha256(profile.read_bytes()).hexdigest()
        for legacy, proposed in ((old, overlay.PAIRED_GUARD), (overlay.OLD_GUARD, new)):
            with patch.multiple(overlay, OLD_GUARD=legacy, PAIRED_GUARD=proposed):
                with self.assertRaises(ValueError):
                    prepare(self.home, output, policy_profile=profile)
            self.assertFalse(output.exists())
        peer = self.make_peer()
        with patch.multiple(overlay, OLD_GUARD=old, PAIRED_GUARD=new):
            prepare(self.home, output, policy_profile=profile, appium_peer=peer,
                    dependency_roots=[peer.parent])
        self.assertEqual((output / "node_modules" / NAME / POLICY).read_bytes(), b"fixture-new")
        self.assertEqual(guard.read_bytes(), b"fixture-old")
        self.assertEqual(profile.read_bytes(), b"fixture-new")

    def test_policy_refuses_external_guard_and_symlink_profile(self):
        guard = self.pkg / POLICY
        external = self.root / "approved"
        external.mkdir()
        saved = external / "old.js"
        saved.write_bytes(b"fixture-old")
        guard.symlink_to(saved)
        profile = self.root / "policy_caps.mjs"
        profile.write_bytes(b"fixture-new")
        with patch.multiple(overlay, OLD_GUARD=sha256(saved.read_bytes()).hexdigest(),
                            PAIRED_GUARD=sha256(profile.read_bytes()).hexdigest()):
            with self.assertRaises(ValueError):
                prepare(self.home, self.target, dependency_roots=[external], policy_profile=profile)
            self.assertEqual(saved.read_bytes(), b"fixture-old")
            self.assertFalse(self.target.exists())
            guard.unlink()
            guard.write_bytes(saved.read_bytes())
            alias = self.root / "alias.js"
            alias.symlink_to(profile)
            with self.assertRaises(ValueError):
                prepare(self.home, self.target, policy_profile=alias)
            self.assertFalse(self.target.exists())
            self.assertEqual(guard.read_bytes(), b"fixture-old")

    def test_refuse_inplace_nested_or_repeated(self):
        for out in (self.home, self.home / "nested"):
            with self.assertRaises(ValueError):
                prepare(self.home, out)
        prepare(self.home, self.target)
        with self.assertRaises(ValueError):
            prepare(self.home, self.target)
        with self.assertRaises(ValueError):
            prepare(self.target, self.root / "again")

    def test_unknown_driver(self):
        (self.pkg / PACKAGES).write_text(CONSTS.replace("io.appium", "other"))
        with self.assertRaises(ValueError):
            prepare(self.home, self.target)
        self.assertFalse(self.target.exists())


if __name__ == "__main__":
    unittest.main()
