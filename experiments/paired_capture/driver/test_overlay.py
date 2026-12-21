"""Build a synthetic npm tree in a private temporary directory. No device."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from overlay import CACHE, ENTRY, HERE, MARKER, NAME, PACKAGES, SERVER, prepare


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
