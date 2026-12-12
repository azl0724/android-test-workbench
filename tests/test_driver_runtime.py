import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch, Mock

from workbench.driver_runtime import (tree_digest, verify_code, ManagedAppium,
                                      RuntimeMismatch, listener_owned, NoRedirect)


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.tree = self.root / "tree"
        self.tree.mkdir()
        (self.tree / "file").write_text("code")

    def test_tree_is_location_independent_but_binds_all_bytes(self):
        (self.tree / "link").symlink_to("file")
        copy = self.root / "copy"
        shutil.copytree(self.tree, copy, symlinks=True)
        original = tree_digest(self.tree)
        self.assertEqual(original, tree_digest(copy))
        (copy / "file").write_text("Code")
        self.assertNotEqual(original, tree_digest(copy))
        (copy / "file").write_text("code")
        (copy / "extra").write_text("injected")
        self.assertNotEqual(original, tree_digest(copy))

    def test_link_escape_and_changed_target_fail(self):
        external = self.root / "external"
        external.mkdir()
        link = self.tree / "node_modules"
        link.symlink_to(external, target_is_directory=True)
        with self.assertRaisesRegex(RuntimeMismatch, "symlink_out_of_scope"):
            tree_digest(self.tree)
        tree_digest(self.tree, {"node_modules": external})
        link.unlink()
        other = self.root / "other"; other.mkdir()
        link.symlink_to(other, target_is_directory=True)
        with self.assertRaisesRegex(RuntimeMismatch, "symlink_out_of_scope"):
            tree_digest(self.tree, {"node_modules": external})

    def test_mode_and_entry_type_are_bound(self):
        original = tree_digest(self.tree)
        (self.tree / "file").chmod(0o755)
        self.assertNotEqual(original, tree_digest(self.tree))
        (self.tree / "file").unlink()
        (self.tree / "file").mkdir()
        self.assertNotEqual(original, tree_digest(self.tree))

    def test_code_drift_never_starts_a_process_or_creates_output(self):
        output = self.root / "output"
        with patch("workbench.driver_runtime.code_identity", return_value={}), \
                patch("workbench.driver_runtime.subprocess.Popen") as spawn, \
                patch("workbench.driver_runtime.subprocess.run") as run:
            service = ManagedAppium(self.tree, self.tree, self.tree / "file", output, self.tree, self.tree)
            with self.assertRaisesRegex(RuntimeMismatch, "code_drift"):
                service.__enter__()
            spawn.assert_not_called(); run.assert_not_called()
            self.assertFalse(output.exists())

    def test_pin_identity_positive_and_each_field_negative(self):
        pin = json.loads((Path(__file__).resolve().parents[1] / "workbench/driver_runtime_pin.json").read_text())
        with patch("workbench.driver_runtime.code_identity", return_value=pin):
            self.assertEqual(verify_code("runtime", "candidate", "node"), pin)
        for field in pin:
            with self.subTest(field=field), patch("workbench.driver_runtime.code_identity",
                                                 return_value={**pin, field: "changed"}):
                with self.assertRaises(RuntimeMismatch):
                    verify_code("runtime", "candidate", "node")

    def test_bundled_helper_role_drift(self):
        from workbench.driver_runtime import _bundled_helpers
        from workbench.run_helper_builds import _BUILDS
        with patch.object(Path,'is_file',return_value=True),patch.object(Path,'is_symlink',return_value=False):
            for index in range(3):
                hashes=[b.sha256 for b in _BUILDS]
                hashes[index]=hashes[(index+1)%3]
                with patch('workbench.driver_runtime.digest',side_effect=hashes):
                    with self.assertRaisesRegex(RuntimeMismatch,'runtime_helper_artifact_drift'):
                        _bundled_helpers(self.tree)

    def test_kernel_listener_requires_only_owned_pid(self):
        for output, code, expected in [("p123\n", 0, True), ("p456\n", 0, False),
                                        ("p123\np456\n", 0, False), ("", 1, False)]:
            with patch("workbench.driver_runtime.subprocess.run", return_value=Mock(stdout=output, returncode=code)):
                self.assertEqual(listener_owned(123, 4725), expected)

    def test_no_redirect_to_unowned_endpoint(self):
        with self.assertRaisesRegex(RuntimeMismatch, "redirect"):
            NoRedirect().redirect_request(None, None, 302, "", {}, "http://other.invalid")

    def test_close_is_bounded_and_only_terminates_owned_process(self):
        import subprocess
        service = ManagedAppium(self.tree, self.tree, self.tree / "file", self.root / "out", self.tree, self.tree)
        service.process = Mock()
        service.process.poll.return_value = None
        service.process.wait.side_effect = [subprocess.TimeoutExpired("owned", 4), 0]
        service.close()
        service.process.terminate.assert_called_once()
        service.process.kill.assert_called_once()
        self.assertEqual(service.process.wait.call_args_list[-1].kwargs, {"timeout": 1})

    def test_fresh_server_cwd_and_environment_do_not_inherit_injection(self):
        from unittest.mock import MagicMock
        process = Mock(pid=123); process.poll.return_value = None
        response = MagicMock()
        response.__enter__.return_value.read1.side_effect = [b'{"value":{"ready":true,"build":{"version":"3.9.0"}}}',b'']
        opener = Mock(); opener.open.return_value = response
        def emit_startup(*args, **kwargs):
            home = kwargs["env"]["APPIUM_HOME"]
            lines = ["Welcome to Appium v3.9.0", f"The APPIUM_HOME environment variable: {home}",
                     "Attempting to load driver uiautomator2...",
                     f"Requiring driver at {self.tree}/build/lib/index.js",
                     "AndroidUiautomator2Driver has been successfully loaded in 0.2s",
                     "- uiautomator2@8.7.3 (automationName 'UiAutomator2')"]
            kwargs["stdout"].write("".join(f"[Appium] {s}\n" for s in lines).encode())
            kwargs["stdout"].flush()
            return process
        with patch("workbench.driver_runtime.verify_code", return_value={}), \
                patch("workbench.driver_runtime.verify_toolchain", return_value={}), \
                patch.dict("os.environ", {"NODE_OPTIONS": "--require unwanted.js", "NODE_PATH": "foreign", "APPIUM_HOME": "foreign"}), \
                patch("workbench.driver_runtime.subprocess.run") as registration, \
                patch("workbench.driver_runtime.subprocess.Popen", side_effect=emit_startup) as spawn, \
                patch("workbench.driver_runtime.listener_owned", return_value=True), \
                patch("workbench.driver_runtime.build_opener", return_value=opener):
            with ManagedAppium(self.tree, self.tree, self.tree / "file", self.root / "out", self.tree, self.tree) as runtime:
                runtime.verify_live()
                self.assertTrue(runtime.url.startswith("http://127.0.0.1:"))
                self.assertIn("/workbench-", runtime.url)
                for call in [registration.call_args, spawn.call_args]:
                    env = call.kwargs["env"]
                    self.assertNotIn("NODE_OPTIONS", env)
                    self.assertNotIn("NODE_PATH", env)
                    self.assertEqual(env["APPIUM_HOME"], str(self.root / "out/appium-home"))
                    self.assertEqual(env["NPM_CONFIG_PREFIX"], str(self.root / "out/npm-global"))
                    self.assertTrue((Path(env["NPM_CONFIG_PREFIX"])/"lib/node_modules").is_dir())
                    self.assertTrue((Path(env["NPM_CONFIG_PREFIX"])/"bin").is_dir())
                    self.assertNotEqual(env["NPM_CONFIG_USERCONFIG"], env["NPM_CONFIG_GLOBALCONFIG"])
                    for name,kind in (("NPM_CONFIG_USERCONFIG","user"), ("NPM_CONFIG_GLOBALCONFIG","global")):
                        self.assertEqual(env[name], str(self.root / ("out/npm-"+kind+".conf")))
                        self.assertEqual(Path(env[name]).read_bytes(), b"")
                        self.assertEqual(Path(env[name]).stat().st_mode & 0o777, 0o600)
                    self.assertEqual(call.kwargs["cwd"], self.root / "out")
                self.assertNotIn("--relaxed-security", spawn.call_args.args[0])
            process.terminate.assert_called_once()

    def test_identity_loss_stops_before_future_session(self):
        service = ManagedAppium(self.tree, self.tree, self.tree / "file", self.root / "out", self.tree, self.tree)
        service.process = Mock(pid=123); service.process.poll.return_value = None
        service.port = 4725
        with patch("workbench.driver_runtime.listener_owned", return_value=False), \
                patch("workbench.driver_runtime.verify_code") as verify:
            with self.assertRaisesRegex(RuntimeMismatch, "identity_lost"):
                service.verify_live()
            verify.assert_not_called()
