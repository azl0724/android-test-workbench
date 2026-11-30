"""Offline coverage for starting an installed Android app by package name."""

import io
from contextlib import redirect_stdout
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import patch

import smoke_settings as smoke


PACKAGE = "com.example.reader"
ACTIVITY = PACKAGE + "/.Home"
MAIN = "android.intent.action.MAIN"
LAUNCHER = "android.intent.category.LAUNCHER"


class InstalledAppTest(unittest.TestCase):
    def test_launcher_targets_requested_package_and_waits_for_label(self):
        old = f'<node package="{PACKAGE}" text="Loading"/>'
        new = f'<node package="{PACKAGE}" content-desc="Library"/>'
        with (
            patch.dict(smoke.os.environ, {"ANDROID_SERIAL": "demo"}),
            patch.object(smoke, "adb", side_effect=["demo device", ACTIVITY]) as adb,
            patch.object(smoke, "api", side_effect=[{"sessionId": "s"}, None, old, new, None]) as api,
            patch.object(smoke.time, "sleep"),
            redirect_stdout(io.StringIO()),
        ):
            smoke.smoke(package=PACKAGE, expected_text="Library")

        adb.assert_called_with("-s", "demo", "shell", "cmd", "package", "resolve-activity",
                               "--brief", "-a", MAIN, "-c", LAUNCHER, "-p", PACKAGE)
        calls = api.call_args_list
        self.assertEqual(calls[0].args[2]["capabilities"]["alwaysMatch"]["appium:appPackage"], PACKAGE)
        method, path, launch = calls[1].args
        self.assertEqual((method, path, launch["script"]), ("POST", "/session/s/execute/sync", "mobile: startActivity"))
        self.assertEqual(launch["args"][0]["component"], ACTIVITY)
        self.assertEqual(launch["args"][0]["action"], MAIN)
        self.assertEqual(launch["args"][0]["categories"], [LAUNCHER])
        self.assertEqual([call.args for call in calls[2:]], [
            ("GET", "/session/s/source"), ("GET", "/session/s/source"), ("DELETE", "/session/s")
        ])

    def test_unresolved_or_foreign_launcher_never_starts_session(self):
        for resolution in ("No activity found", "com.other.app/.Other"):
            with (
                self.subTest(resolution=resolution),
                patch.dict(smoke.os.environ, {"ANDROID_SERIAL": "demo"}),
                patch.object(smoke, "adb", side_effect=["demo device", resolution]),
                patch.object(smoke, "api") as api,
            ):
                with self.assertRaises(RuntimeError):
                    smoke.smoke(package=PACKAGE)
                api.assert_not_called()

    def test_visible_text_or_description_can_match(self):
        for attr in ("text", "content-desc"):
            with self.subTest(attr=attr):
                xml = f'<node package="{PACKAGE}" displayed="true" {attr}="Library"/>'
                self.assertTrue(smoke.readable(xml, PACKAGE, "Library"))

    def test_partial_hidden_and_other_package_labels_do_not_match(self):
        for xml in (
            f'<node package="{PACKAGE}" text="Library books"/>',
            f'<node package="{PACKAGE}" displayed="false" content-desc="Library"/>',
            '<node package="com.other.app" text="Library"/>',
        ):
            with self.subTest(xml=xml):
                self.assertFalse(smoke.readable(xml, PACKAGE, "Library"))

    def test_help_lists_both_options_offline(self):
        script = Path(smoke.__file__)
        output = io.StringIO()
        with (
            patch.object(sys, "argv", [str(script), "--help"]),
            patch("subprocess.run", side_effect=AssertionError("Help must work without ADB")),
            redirect_stdout(output),
            self.assertRaises(SystemExit) as exit_result,
        ):
            runpy.run_path(str(script), run_name="__main__")
        self.assertEqual(exit_result.exception.code, 0)
        for option in ("--package", "--expect-text"):
            self.assertIn(option, output.getvalue())


if __name__ == "__main__":
    unittest.main()
