import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench.rules import load_rules, run_rules, validate_rules


PACKAGE = "example.reader"


class ShelfDevice:
    """Keep UI state and stored state distinct so the test can expose lost saves."""

    def __init__(self, persist):
        self.persist = persist
        self.stored = False
        self.added = False
        self.page = ""
        self.active = PACKAGE

    def restart(self):
        self.added = self.stored
        self.page = "Home"

    def foreground(self):
        return self.active

    def source(self):
        item = "Example Book" if self.page == "Shelf" and self.added else self.page
        return (f'<node package="{PACKAGE}" text="{item}" content-desc="Home label"'
                ' resource-id="example.reader:id/title"/>')

    def tap(self, selector):
        if selector == {"text": "Add"}:
            self.added = True
            self.stored = self.persist
        elif selector == {"text": "Shelf"}:
            self.page = "Shelf"

    def input(self, selector, value):
        self.last_value = value


def rule(*steps):
    return {"id": "shelf.persist", "name": "Shelf contents", "timeout": 0, "steps": list(steps)}


PERSIST = rule({"require": {"text": "Home"}}, {"tap": {"text": "Add"}},
               {"restart": True}, {"tap": {"text": "Shelf"}}, {"expect": {"text": "Example Book"}})


class RulesTest(unittest.TestCase):
    def test_lost_save_reproduced_and_retest_on_fixed_app(self):
        calls = []

        def evidence(label):
            calls.append(label)
            return [f"evidence/{label}.png"]

        result = run_rules(ShelfDevice(False), PACKAGE, [PERSIST], repeats=2, evidence=evidence)
        self.assertEqual(result["coverage"][0]["status"], "failed")
        issue, = result["issues"]
        self.assertEqual((issue["failures"], issue["attempts"], issue["observed"]), (2, 2, 2))
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(issue["evidence"]), 2)
        self.assertIn("重启", issue["steps"][3])
        fixed = run_rules(ShelfDevice(True), PACKAGE, [PERSIST], repeats=2)
        self.assertEqual(fixed["coverage"][0]["status"], "passed")
        self.assertEqual(fixed["issues"], [])

    def test_missing_precondition_blocks_without_issues(self):
        spec = rule({"require": {"text": "Logged in"}}, {"expect": {"text": "Book"}})
        result = run_rules(ShelfDevice(True), PACKAGE, [spec])
        self.assertEqual(result["coverage"][0]["status"], "blocked")
        self.assertEqual(result["issues"], [])

    def test_checks_target_package_and_comparable_observations(self):
        samples = [
            '<node package="other.app" text="Example Book"/>',
            f'<root><node package="{PACKAGE}" text="Home"/><node package="android" text="Permissions"/></root>',
            f'<node package="{PACKAGE}" displayed="false" text="Example Book"/>',
            f'<node package="{PACKAGE}" class="android.view.SurfaceView"/>',
            '<bad',
        ]
        for xml in samples:
            with self.subTest(xml=xml):
                device = ShelfDevice(True)
                with patch.object(device, "source", return_value=xml):
                    result = run_rules(device, PACKAGE, [rule({"expect_absent": {"text": "Example Book"}})])
                self.assertEqual(result["coverage"][0]["status"], "blocked")
                self.assertEqual(result["issues"], [])

    def test_outside_foreground_overrides_stale_target_nodes(self):
        device = ShelfDevice(False)
        device.active = "com.android.settings"
        result = run_rules(device, PACKAGE, [rule({"expect": {"text": "Home"}})])
        self.assertEqual(result["coverage"][0]["status"], "blocked")
        self.assertFalse(result["issues"])

    def test_reference_reports_empirical_counts_even_when_intermittent(self):
        device = ShelfDevice(False)
        original = device.source

        def view():
            device.active = "other"
            return original()

        with patch.object(device, "source", side_effect=view):
            result = run_rules(device, PACKAGE, [rule({"expect": {"text": "Absent"}})], repeats=2)
        issue, = result["issues"]
        self.assertEqual(result["coverage"][0]["status"], "mixed")
        self.assertEqual((issue["attempts"], issue["observed"], issue["failures"]), (2, 1, 1))

    def test_transient_target_appearance_is_observed(self):
        device = ShelfDevice(True)
        start = '<node package="other.app" text="Splash"/>'
        with patch.object(device, "source", side_effect=[start, device.source()]), patch("workbench.rules.time.sleep"):
            spec = dict(rule({"expect": {"desc": "Home label"}}), timeout=1)
            self.assertEqual(run_rules(device, PACKAGE, [spec])["coverage"][0]["status"], "passed")

    def test_exact_id_and_absent_are_observable(self):
        spec = rule({"expect": {"id": "example.reader:id/title"}}, {"expect_absent": {"text": "Hom"}})
        self.assertEqual(run_rules(ShelfDevice(True), PACKAGE, [spec])["coverage"][0]["status"], "passed")

    def test_input_secret_redacted_and_missing_variable_is_preflight_block(self):
        spec = rule({"input": {"selector": {"id": "secret"}, "env": "WB_TEST_PASSWORD"}},
                    {"expect": {"text": "Absent"}})
        device = ShelfDevice(True)
        with patch.dict("os.environ", {"WB_TEST_PASSWORD": "s3nsitive-test-value"}):
            result = run_rules(device, PACKAGE, [spec], evidence=lambda _: self.fail("sensitive capture"))
            self.assertEqual(device.last_value, "s3nsitive-test-value")
            self.assertNotIn("s3nsitive-test-value", json.dumps(result, ensure_ascii=False))
            self.assertFalse(result["issues"][0]["evidence"])
        with patch.dict("os.environ", {}, clear=True), patch.object(device, "restart") as restart:
            result = run_rules(device, PACKAGE, [spec])
            restart.assert_not_called()
            self.assertEqual(result["coverage"][0]["status"], "blocked")

    def test_driver_failure_never_emits_input_or_files(self):
        device = ShelfDevice(True)
        spec = rule({"input": {"selector": {"text": "Search"}, "value": "literal-private"}},
                    {"expect": {"text": "Results"}})
        with patch.object(device, "input", side_effect=RuntimeError("literal-private")):
            result = run_rules(device, PACKAGE, [spec])
        self.assertEqual(result["coverage"][0]["status"], "blocked")
        self.assertNotIn("literal-private", json.dumps(result, ensure_ascii=False))
        self.assertEqual(result["issues"], [])

    def test_evidence_error_does_not_drop_assertion_failure(self):
        def capture(_):
            raise OSError("disk full")
        result = run_rules(ShelfDevice(True), PACKAGE, [rule({"expect": {"text": "Missing"}})], evidence=capture)
        self.assertEqual(result["issues"][0]["failures"], 1)
        self.assertIn("OSError", result["coverage"][0]["attempts"][0]["evidence_note"])

    def test_strict_schema_prevalidation(self):
        miss = {"expect": {"text": "label"}}
        inputs = [
            [rule({"click": "x"})], [rule({"expect": {"id": ""}})], [rule({"tap": {"id": "ok"}})],
            [rule({"back": 1}, miss)], [dict(rule(miss), timeout=float("nan"))], [rule(miss)]*2,
            [rule({"input": {"selector": {"id": "x"}, "value": "a", "env": "X"}}, miss)],
            [dict(rule(miss), typo=4)], [dict(rule(miss), id="../escape")],
        ]
        for fixture in inputs:
            with self.subTest(fixture=fixture), self.assertRaises(ValueError):
                validate_rules(fixture)
        device = ShelfDevice(False)
        with patch.object(device, "restart") as start, self.assertRaises(ValueError):
            run_rules(device, PACKAGE, [rule(miss), rule({"tap": {"id": "ok"}})])
        start.assert_not_called()

    def test_read_json_and_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "flows.json"
            path.write_text(json.dumps({"rules": [PERSIST]}), encoding="utf-8-sig")
            self.assertEqual(load_rules(path), [PERSIST])
            path.write_text('{"rules":[],"rules":[]}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                load_rules(path)
