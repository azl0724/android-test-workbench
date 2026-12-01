"""Protocol-level tests with simulated ADB and Appium responses."""

import base64
import unittest
from unittest.mock import patch

from workbench.android import AndroidDevice, _literal, _parse_exit_records


PACKAGE = "com.example.reader"
SERIAL = "DEVICE123"
ELEMENT = "element-6066-11e4-a52e-4f735466cecf"


class DriverTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(AndroidDevice, "_admit_lifecycle"))
        self.adb = self.enterContext(patch("workbench.android.adb"))
        self.api = self.enterContext(patch("workbench.android.api"))
        self.enterContext(patch("workbench.android.time.sleep"))
        self.adb.side_effect = [
            f"{SERIAL} device", PACKAGE + "/.Main", "  versionName=2.1\n  codePath=/data/app",
            "14", "Pixel",
        ]
        self.foreground = PACKAGE
        self.matches = [{ELEMENT: "ab/c"}]
        self.xml = f'<node package="{PACKAGE}" text="Ready"/>'
        self.api.side_effect = self.reply
        self.device = AndroidDevice(PACKAGE, serial=SERIAL)

    def reply(self, method, path, body=None):
        if path == "/session":
            return {"sessionId": "session1"}
        if path.endswith("/execute/sync") and body["script"] == "mobile: getCurrentPackage":
            return self.foreground
        if path.endswith("/elements"):
            return self.matches
        if path.endswith("/source"):
            return self.xml
        if path.endswith("/screenshot"):
            return base64.b64encode(b"\x89PNG\r\n\x1a\nfixture").decode()
        return None

    def test_session_selects_target_and_preserves_data_on_restart(self):
        with self.device as device:
            caps = self.api.call_args.args[2]["capabilities"]["alwaysMatch"]
            self.assertEqual(caps["appium:udid"], SERIAL)
            self.assertTrue(caps["appium:noReset"])
            self.assertFalse(caps["appium:autoLaunch"])
            self.assertEqual(device.metadata, {"package": PACKAGE, "model": "Pixel",
                                              "version": "2.1", "android_version": "14"})
            device.restart()
            method, path, payload = self.api.call_args.args
            self.assertEqual((method, path, payload["script"]),
                             ("POST", "/session/session1/execute/sync", "mobile: startActivity"))
            launch = payload["args"][0]
            self.assertTrue(launch["stop"])
            self.assertTrue(launch["wait"])
            self.assertEqual(launch["component"], f"{PACKAGE}/.Main")
            self.assertEqual(launch["categories"], ["android.intent.category.LAUNCHER"])
        self.api.assert_called_with("DELETE", "/session/session1")
        with self.assertRaisesRegex(RuntimeError, "closed"):
            device.source()

    def test_foreign_launcher_does_not_create_session(self):
        self.adb.side_effect = [f"{SERIAL} device", "other.package/.Activity"]
        with self.assertRaisesRegex(RuntimeError, "launcher"):
            with self.device:
                self.fail("unexpected session")
        self.api.assert_not_called()

    def test_locator_is_exact_visible_and_package_scoped(self):
        label = """Read "Alice's" book"""
        with self.device as device:
            device.tap({"desc": label})
            lookup = next(c.args[2] for c in self.api.call_args_list if c.args[1].endswith("/elements"))
            self.assertEqual(lookup, {"using": "xpath", "value":
                f"//*[@package='{PACKAGE}' and not(@displayed='false') and @content-desc="
                + """concat('Read "Alice', "'", 's" book')]"""})
            self.api.assert_called_with("POST", "/session/session1/element/ab%2Fc/click", {})
        self.assertEqual(_literal("Alice's"), '"Alice\'s"')

    def test_no_click_when_zero_or_multiple_matches(self):
        with self.device as device:
            for matches in ([], [{ELEMENT: "a"}, {ELEMENT: "b"}]):
                with self.subTest(matches=matches):
                    self.matches = matches
                    with self.assertRaisesRegex(RuntimeError, "one visible"):
                        device.tap({"id": "header"})
        self.assertFalse(any(c.args[1].endswith("/click") for c in self.api.call_args_list))

    def test_observe_foreign_screen_but_block_actions(self):
        self.foreground = "com.android.permissioncontroller"
        self.xml = f'<node package="{self.foreground}"/>'
        with self.device as device:
            self.assertEqual(device.source(), self.xml)
            for fn in (lambda: device.tap({"text": "Allow"}), device.back, lambda: device.scroll("up")):
                with self.assertRaisesRegex(RuntimeError, "outside target"):
                    fn()
        self.assertFalse(any(c.args[1].endswith(("/back", "/elements")) for c in self.api.call_args_list))

    def test_foreground_change_after_lookup_does_not_click(self):
        def change_focus(method, path, body=None):
            response = self.reply(method, path, body)
            if path.endswith("/elements"):
                self.foreground = "com.android.chrome"
            return response

        self.api.side_effect = change_focus
        with self.device as device, self.assertRaisesRegex(RuntimeError, "outside target"):
            device.tap({"text": "Open"})
        self.assertFalse(any(c.args[1].endswith("/click") for c in self.api.call_args_list))

    def test_inputs_use_session_scoped_endpoint(self):
        with self.device as device:
            device.input({"id": "search"}, "作者")
            self.api.assert_called_with("POST", "/session/session1/element/ab%2Fc/value", {"text": "作者"})
            self.assertTrue(any(c.args[1].endswith("/clear") for c in self.api.call_args_list))

    def test_scroll_targets_single_scrollable_element(self):
        with self.device as device:
            device.scroll("down")
            payload = self.api.call_args.args[2]
            self.assertEqual(payload, {"script": "mobile: scrollGesture", "args": [
                {"elementId": "ab/c", "direction": "down", "percent": 0.8}]})
            self.matches *= 2
            with self.assertRaisesRegex(RuntimeError, "found 2"):
                device.scroll("up")

    def test_invalid_selectors_fail_before_touching_screen(self):
        with self.device as device:
            for selector in ({}, {"id": "x", "text": "foo"}, {"xpath": "//node"}, {"text": ""}):
                with self.assertRaises(ValueError):
                    device.tap(selector)
        self.assertFalse(any(c.args[1].endswith("/elements") for c in self.api.call_args_list))

    def test_transitions_get_two_matching_frames_and_decode_png(self):
        frames = iter(["<loading/>", "<ready/>", "<ready/>"])
        self.api.side_effect = lambda m, p, b=None: next(frames) if p.endswith("/source") else self.reply(m, p, b)
        with self.device as device:
            self.assertEqual(device.source(), "<ready/>")
            self.assertEqual(device.screenshot(), b"\x89PNG\r\n\x1a\nfixture")

    def test_cleanup_failure_keeps_original_exception(self):
        def faulty(method, path, body=None):
            if method == "DELETE":
                raise RuntimeError("cleanup problem")
            return self.reply(method, path, body)

        self.api.side_effect = faulty
        with self.assertRaisesRegex(RuntimeError, "test failure") as e:
            with self.device:
                raise RuntimeError("test failure")
        self.assertIn("cleanup problem", e.exception.__notes__[0])



class ExitHistoryTests(unittest.TestCase):
    header = "ACTIVITY MANAGER PROCESS EXIT INFO (dumpsys activity exit-info)\n"

    def record(self, reason, *, process=PACKAGE, stamp="2026-11-30 21:27:00.861", number=1,
               pid=5291, desc="secret customer data"):
        return (f"    ApplicationExitInfo #{number}:\n"
                f"      timestamp={stamp} pid={pid} realUid=10052\n"
                f"      process={process} reason={reason} subreason=0 (UNKNOWN) status=0\n"
                f"      description={desc} trace=/data/tracefile\n")

    def test_target_package_branches_and_foreign_sections(self):
        output = (self.header + f"  package: {PACKAGE}\n"
                  + self.record("4 (APP CRASH)") + self.record("5 (APP CRASH(NATIVE))", process=PACKAGE + ":web")
                  + self.record("6 (ANR)", stamp="2026-11-30 21:27:10.555")
                  + self.record("6 (ANR)", process=PACKAGE + ".other")
                  + "  package: com.other\n" + self.record("4 (APP CRASH)", pid=899))
        items = _parse_exit_records(output, PACKAGE)
        self.assertEqual(["process_crash", "process_crash", "process_anr"], [r["kind"] for r in items])
        self.assertEqual(len({r["key"] for r in items}), 3)
        for item in items:
            self.assertEqual(set(item), {"key", "kind", "detail"})
            self.assertNotIn("customer", item["detail"])
            self.assertNotIn("/data", item["detail"])

    def test_ignores_non_fault_reasons_and_atypical_records(self):
        for reason in ("10 (USER REQUESTED)", "9 (USER STOPPED)", "3 (LOW MEMORY)",
                       "2 (SIGNALED)", "99 (CRASH)", "12 (DEPENDENCY DIED)"):
            with self.subTest(reason=reason):
                raw = self.record(reason, desc="CRASH reason=6 (ANR)")
                self.assertEqual(_parse_exit_records(raw, PACKAGE), [])
        self.assertEqual(_parse_exit_records(self.record("4", stamp="n/a"), PACKAGE), [])
        self.assertEqual(_parse_exit_records("unknown command: exit-info", PACKAGE), [])

    def test_text_reasons_and_epoch_timestamp(self):
        for reason, kind in (("REASON_CRASH_NATIVE", "process_crash"), ("CRASH", "process_crash"),
                             ("APP NOT RESPONDING", "process_anr")):
            with self.subTest(reason=reason):
                record = self.record(reason, stamp="1796070025123")
                [item] = _parse_exit_records(record, PACKAGE)
                self.assertEqual(item["kind"], kind)

    def test_snapshot_ignores_old_events_rank_and_duplicate_entries(self):
        d = AndroidDevice(PACKAGE)
        d._path, d._active_serial = "/session/test", SERIAL
        old = self.header + self.record("4 (APP CRASH)")
        new = self.record("6 (ANR)", stamp="2026-11-30 21:29:20.555", number=0)
        with patch("workbench.android.adb", side_effect=[
            old, old + new + new, old.replace("#1:", "#3:") + new.replace("#0:", "#1:")
        ]) as adb:
            self.assertEqual(d.exit_events(), [])
            [first] = d.exit_events()
            self.assertEqual(d.exit_events(), [first])
        adb.assert_called_with("-s", SERIAL, "shell", "dumpsys", "activity", "exit-info", PACKAGE)

    def test_missing_capability_and_unreadable_baseline(self):
        d = AndroidDevice(PACKAGE)
        d._path, d._active_serial = "/session/test", SERIAL
        with patch("workbench.android.adb", side_effect=[RuntimeError("not connected"),
                   self.header + self.record("4"), "Unknown command: exit-info"]) as adb:
            self.assertEqual(d.exit_events(), [])
            self.assertEqual(d.exit_events(), [])
            self.assertEqual(d.exit_events(), [])
            self.assertEqual(d.exit_events(), [])
            self.assertEqual(adb.call_count, 3)


if __name__ == "__main__":
    unittest.main()
