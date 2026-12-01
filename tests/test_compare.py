import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from workbench import cli
from workbench.compare import compare_reports, load_report, markdown, write_comparison


ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "docs/acceptance/reader"


def archived(name):
    return load_report(ARCHIVE / name / "report.json")


class CompareTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.old = archived("buggy")
        self.current = archived("fixed-help")
        self.counter = 0

    def run_cli(self, old=None, current=None, expected=2):
        self.counter += 1
        run = self.root / str(self.counter)
        run.mkdir()
        baseline, latest = run / "old.json", run / "current.json"
        baseline.write_text(json.dumps(self.old if old is None else old), encoding="utf-8")
        latest.write_text(json.dumps(self.current if current is None else current), encoding="utf-8")
        before = baseline.read_bytes(), latest.read_bytes()
        output = run / "output"
        result = subprocess.run([sys.executable, "-m", "workbench", "compare", "--baseline", str(baseline),
                                 "--current", str(latest), "--output", str(output)], cwd=ROOT,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        self.assertEqual(before, (baseline.read_bytes(), latest.read_bytes()))
        data = None
        if (output / "comparison.json").exists():
            data = json.loads((output / "comparison.json").read_text())
            self.assertEqual(data["exit_code"], expected)
            self.assertEqual((output / "comparison.md").read_text(), markdown(data))
        return data, output

    def test_real_archives_cli(self):
        for name, outcome, failures, code in (("fixed-shelf", "passed", 0, 0),
                                               ("fixed-help", "not_observed", 0, 0),
                                               ("crash-repeat", "reproduced", 2, 1)):
            with self.subTest(name=name):
                data, _ = self.run_cli(current=archived(name), expected=code)
                self.assertEqual(data["outcome"], outcome)
                self.assertTrue(data["complete"])
                self.assertEqual(data["counts"], dict(total=2, valid=2, failures=failures))
                self.assertEqual(len(data["issues"]), 2)  # nested mirrors never add issues
                self.assertEqual(sum(i["outcome"] == "not_retested" for i in data["issues"]), 1)

    def mixed_system(self, second):
        current = archived("crash-repeat")
        row = current["exploration"]["coverage"][0]
        row["status"] = "mixed"
        row["attempts"][1] = dict(status=second, step=1, reason="fixture")
        current["exploration"]["summary"]["statuses"] = {"reproduced": 1, second: 1}
        for item in (current["issues"][0], current["exploration"]["issues"][0]):
            item.update(failures=1, occurrences=1, observed=1 if second == "blocked" else 2)
        return current

    def test_observed_failure_and_blocked_keeps_evidence_with_or_without_errors(self):
        for errors in ([], ["KeyboardInterrupt"]):
            current = self.mixed_system("blocked")
            current["errors"] = errors
            data, _ = self.run_cli(current=current)
            self.assertEqual(data["outcome"], "reproduced")
            self.assertFalse(data["complete"])
            self.assertEqual(data["counts"], dict(total=2, valid=1, failures=1))
            self.assertEqual(data["attempts"][0]["source"]["exit_detail"],
                             current["exploration"]["coverage"][0]["attempts"][0]["exit_detail"])

    def test_complete_intermittent_failure_is_exit_one(self):
        data, _ = self.run_cli(current=self.mixed_system("not_observed"), expected=1)
        self.assertTrue(data["complete"])
        self.assertEqual(data["counts"], dict(total=2, valid=2, failures=1))

    def test_complete_failure_with_error_is_exit_two_and_keeps_failure(self):
        current = archived("crash-repeat")
        current["errors"] = ["interrupted"]
        data, _ = self.run_cli(current=current)
        self.assertEqual(data["outcome"], "reproduced")
        self.assertEqual(data["counts"]["failures"], 2)

    def test_invalid_schema_package_binding_and_ids(self):
        cases = []
        for field, value in (("schema", 2), ("schema", True), ("package", ""),
                             ("package", "other.package"), ("mode", "run"), ("issues", {})):
            item = copy.deepcopy(self.current)
            item[field] = value
            cases.append(item)
        for field in ("issue", "started_at", "version"):
            item = copy.deepcopy(self.current)
            item["baseline"][field] = "different"
            cases.append(item)
        item = archived("crash-repeat")
        item["issues"].append(copy.deepcopy(item["issues"][0]))
        cases.append(item)
        for current in cases:
            with self.subTest(current=current):
                data, _ = self.run_cli(current=current)
                self.assertIsNone(data)
        old = copy.deepcopy(self.old)
        old["issues"].append(copy.deepcopy(old["issues"][0]))
        self.assertIsNone(self.run_cli(old=old)[0])
        old = copy.deepcopy(self.old)
        del old["environment"]["version"]
        self.assertIsNone(self.run_cli(old=old)[0])

    def test_rule_hashes_absent_empty_changed(self):
        for value in ({}, {"auto.library-persistence": ""}, {"auto.library-persistence": "changed"}, None):
            current = archived("fixed-shelf")
            current["rule_hashes"] = value
            self.assertIsNone(self.run_cli(current=current)[0])
        old = copy.deepcopy(self.old)
        old["rule_hashes"] = {}
        self.assertIsNone(self.run_cli(old=old, current=archived("fixed-shelf"))[0])

    def test_empty_issues_exit_zero_is_not_full_pass(self):
        for change in ("no_coverage", "no_attempts", "no_errors", "blocked", "early", "mixed", "wrong_path"):
            current = copy.deepcopy(self.current)
            row = current["exploration"]["coverage"][0]
            if change == "no_coverage":
                current["exploration"]["coverage"] = []
            elif change == "no_attempts":
                row["attempts"] = []
            elif change == "no_errors":
                del current["errors"]
            elif change == "blocked":
                row["attempts"][0]["status"] = "blocked"
            elif change == "early":
                row["attempts"][0]["step"] = 0
            elif change == "mixed":
                row["status"] = "mixed"
            else:
                row["path"] = [{"tap": {"text": "Other"}}]
            with self.subTest(change=change):
                data, _ = self.run_cli(current=current)
                self.assertFalse(data["complete"])
                self.assertEqual(data["outcome"], "inconclusive")

    def test_system_missing_path_differs_from_empty_startup_path(self):
        old = copy.deepcopy(self.old)
        del old["issues"][0]["path"]
        self.assertIsNone(self.run_cli(old=old)[0])
        old["issues"][0]["path"] = []
        current = copy.deepcopy(self.current)
        row = current["exploration"]["coverage"][0]
        row["path"] = []
        for attempt in row["attempts"]:
            attempt["step"] = 0
        data, _ = self.run_cli(old=old, current=current, expected=0)
        self.assertEqual(data["outcome"], "not_observed")
        del row["path"]
        self.assertEqual(self.run_cli(old=old, current=current)[0]["outcome"], "inconclusive")

    def test_path_order_and_kind_and_package_must_match(self):
        old = copy.deepcopy(self.old)
        old["issues"][0]["path"].append({"tap": {"text": "Details"}})
        current = copy.deepcopy(self.current)
        row = current["exploration"]["coverage"][0]
        row["path"] = list(reversed(old["issues"][0]["path"]))
        self.run_cli(old=old, current=current)
        for key, value in (("package", "other.package"), ("kind", "ANR"), ("path", [])):
            current = archived("crash-repeat")
            current["issues"][0][key] = value
            data, _ = self.run_cli(current=current)
            self.assertEqual(data["outcome"], "inconclusive")

    def test_duplicate_coverage_and_contradictory_counts(self):
        current = archived("crash-repeat")
        current["issues"][0]["failures"] = 99
        data, _ = self.run_cli(current=current)
        self.assertEqual(data["counts"]["failures"], 2)
        self.assertEqual(data["outcome"], "reproduced")
        current = copy.deepcopy(self.current)
        current["exploration"]["coverage"] *= 2
        self.run_cli(current=current)
        current = copy.deepcopy(self.current)
        current["exploration"]["summary"]["attempts"] = 99
        self.run_cli(current=current)

    def test_business_must_reach_original_assertion(self):
        for key, value in (("step", 9), ("steps", []), ("operation", "tap"),
                           ("attempt", True), ("status", "blocked")):
            current = archived("fixed-shelf")
            current["validation"]["coverage"][0]["attempts"][0][key] = value
            data, _ = self.run_cli(current=current)
            self.assertFalse(data["complete"])
        current = archived("fixed-shelf")
        current["validation"]["coverage"][0]["rule_id"] = "other"
        self.run_cli(current=current)

    def test_business_failure_and_mixed(self):
        current = archived("fixed-shelf")
        current["exit_code"] = 1  # A real retest with issues reports source exit 1.
        current["validation"] = copy.deepcopy(self.old["validation"])
        current["issues"] = copy.deepcopy(self.old["validation"]["issues"])
        data, _ = self.run_cli(current=current, expected=1)
        self.assertEqual(data["counts"]["failures"], 2)
        current["validation"]["coverage"][0]["status"] = "mixed"
        current["validation"]["coverage"][0]["attempts"][1]["status"] = "passed"
        current["issues"][0]["failures"] = 1
        current["validation"]["issues"] = copy.deepcopy(current["issues"])
        data, _ = self.run_cli(current=current, expected=1)
        self.assertEqual(data["counts"]["failures"], 1)

    def test_business_failure_blocked_and_late_blocked(self):
        current = archived("fixed-shelf")
        current["validation"] = copy.deepcopy(self.old["validation"])
        current["issues"] = copy.deepcopy(self.old["validation"]["issues"])
        row = current["validation"]["coverage"][0]
        row["status"] = "mixed"
        row["attempts"][1]["status"] = "blocked"
        current["issues"][0].update(failures=1, observed=1)
        data, _ = self.run_cli(current=current)
        self.assertEqual(data["outcome"], "reproduced")
        self.assertEqual(data["counts"], dict(total=2, valid=1, failures=1))
        row["attempts"][1]["step"] = 11
        row["attempts"][1]["steps"].append("later blocked operation")
        row["attempts"][1]["operation"] = "tap"
        current["issues"][0]["observed"] = 2
        data, _ = self.run_cli(current=current)
        self.assertEqual(data["counts"], dict(total=2, valid=2, failures=1))
        self.assertFalse(data["complete"])

    def test_malformed_sections_and_interrupted_attempts(self):
        for field in ("exploration", "validation"):
            for value in (None, [], {}, {"coverage": [None]}):
                current = copy.deepcopy(self.current)
                current[field] = value
                self.run_cli(current=current)
        for status in ("interrupted", "unknown", None):
            current = copy.deepcopy(self.current)
            current["exploration"]["coverage"][0]["attempts"][0]["status"] = status
            self.run_cli(current=current)
        current = archived("fixed-shelf")
        current["errors"] = ["interrupted after assertions"]
        self.assertEqual(self.run_cli(current=current)[0]["outcome"], "inconclusive")

    def test_malformed_second_attempt_preserves_first_failure(self):
        for invalid in (None, {}, {"status": []}):
            current = self.mixed_system("blocked")
            current["exploration"]["coverage"][0]["attempts"][1] = invalid
            data, _ = self.run_cli(current=current)
            self.assertEqual(data["outcome"], "reproduced")
            self.assertEqual(data["counts"], dict(total=2, valid=1, failures=1))
        for path in ([None], [{"tap": {}}], [{"other": "operation"}]):
            old = copy.deepcopy(self.old)
            old["issues"][0]["path"] = path
            self.assertIsNone(self.run_cli(old=old)[0])

    def test_markdown_treats_external_text_as_literal(self):
        hostile = '<img src=x onerror=alert(1)> [`x`](https://example.test) ```\n# injected\u202e'
        self.old["issues"][0]["title"] = hostile
        self.current["exploration"]["coverage"][0]["attempts"][0]["reason"] = hostile
        data, output = self.run_cli(expected=0)
        text = (output / "comparison.md").read_text()
        self.assertNotIn("\n# injected", text)
        self.assertNotIn("\u202e", text)
        self.assertIn("```` ", text)
        self.assertEqual(data["issues"][0]["title"], hostile)

    def test_cto_stale_nested_failure_never_becomes_pass(self):
        current = archived("fixed-shelf")
        current["validation"]["issues"] = copy.deepcopy(self.old["validation"]["issues"])
        data, _ = self.run_cli(current=current)
        self.assertFalse(data["complete"])
        self.assertEqual(data["outcome"], "inconclusive")
        self.assertEqual(data["counts"], dict(total=2, valid=2, failures=0))
        self.assertIn("validation issues 镜像与顶层 issues 矛盾", data["reasons"])

    def test_consistent_mirrors_are_not_counted_twice(self):
        for name in ("fixed-shelf", "crash-repeat"):
            current = archived(name)
            data, _ = self.run_cli(current=current, expected=0 if name == "fixed-shelf" else 1)
            self.assertTrue(data["complete"])
            self.assertEqual(data["counts"]["total"], 2)
            self.assertEqual(data["counts"]["failures"], 0 if name == "fixed-shelf" else 2)

    def test_mirror_missing_duplicate_different_or_wrong_section(self):
        for change in ("missing", "duplicate", "counter", "path", "section"):
            current = archived("crash-repeat")
            mirrors = current["exploration"]["issues"]
            if change == "missing":
                mirrors.clear()
            elif change == "duplicate":
                mirrors.append(copy.deepcopy(mirrors[0]))
            elif change == "counter":
                mirrors[0]["failures"] = 9
            elif change == "path":
                mirrors[0]["path"] = []
            else:
                current["validation"]["issues"] = mirrors
                current["exploration"]["issues"] = []
            with self.subTest(change=change):
                data, _ = self.run_cli(current=current)
                self.assertEqual(data["outcome"], "reproduced")
                self.assertEqual(data["counts"], dict(total=2, valid=2, failures=2))
                self.assertTrue(any("镜像" in reason for reason in data["reasons"]))

    def test_invalid_json_and_duplicate_keys_cli(self):
        for text in ('{', '{"schema":1,"schema":1}', '{"schema":NaN}', '[]'):
            bad = self.root / "bad.json"
            bad.write_text(text)
            result = subprocess.run([sys.executable, "-m", "workbench", "compare", "--baseline", str(bad),
                                     "--current", str(ARCHIVE / "fixed-help/report.json"),
                                     "--output", str(self.root / "out")], cwd=ROOT, capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertFalse((self.root / "out").exists())

    def test_main_dispatches_before_execute_or_device(self):
        with patch.object(cli, "execute", side_effect=AssertionError("device path")) as execute:
            code = cli.main(["compare", "--baseline", str(ARCHIVE / "buggy/report.json"),
                             "--current", str(ARCHIVE / "fixed-help/report.json"),
                             "--output", str(self.root / "offline")])
        self.assertEqual(code, 0)
        execute.assert_not_called()

    def test_output_existing_files_directories_and_dangling_links(self):
        data = compare_reports(self.old, self.current)
        for name in ("comparison.json", "comparison.md", "unrelated"):
            for kind in ("file", "directory", "link"):
                with self.subTest(name=name, kind=kind):
                    output = self.root / (name + kind)
                    output.mkdir()
                    existing = output / name
                    if kind == "file":
                        existing.write_text("keep")
                    elif kind == "directory":
                        existing.mkdir()
                    else:
                        existing.symlink_to(output / "missing")
                    with self.assertRaises(ValueError):
                        write_comparison(output, data)
                    self.assertTrue(existing.exists() or existing.is_symlink())
                    if kind == "file":
                        self.assertEqual(existing.read_text(), "keep")
        real = self.root / "real"
        real.mkdir()
        link = self.root / "link"
        link.symlink_to(real, target_is_directory=True)
        with self.assertRaises(ValueError):
            write_comparison(link / "child", data)
        self.assertEqual(list(real.iterdir()), [])

    def test_second_write_failure_cleans_only_own_files(self):
        data = compare_reports(self.old, self.current)
        output = self.root / "failed"
        original = Path.open

        def fail_second(path, *args, **kwargs):
            if path.name == "comparison.md":
                (output / "unrelated").write_text("keep")
                raise OSError("write failure")
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", fail_second), self.assertRaises(OSError):
            write_comparison(output, data)
        self.assertEqual([p.name for p in output.iterdir()], ["unrelated"])
        self.assertEqual((output / "unrelated").read_text(), "keep")

    def test_file_created_between_output_check_and_open_is_preserved(self):
        import os
        data = compare_reports(self.old, self.current)
        output = self.root / "race"
        original = os.link

        def create_second(source, path):
            if path.name == "comparison.md":
                path.write_text("someone else")
            return original(source, path)

        with patch("workbench.compare.os.link", create_second), self.assertRaises(FileExistsError):
            write_comparison(output, data)
        self.assertEqual((output / "comparison.md").read_text(), "someone else")
        self.assertFalse((output / "comparison.json").exists())

    def test_replaced_published_file_survives_later_publication_failure(self):
        import os
        data = compare_reports(self.old, self.current)
        output = self.root / "replaced"
        original = os.link
        def fail_second(source, path):
            if path.name == "comparison.md":
                first = output / "comparison.json"
                first.unlink()
                first.write_text("user replacement")
                raise OSError("publish failed")
            return original(source, path)
        with patch("workbench.compare.os.link", fail_second), self.assertRaises(OSError):
            write_comparison(output, data)
        self.assertEqual([p.name for p in output.iterdir()], ["comparison.json"])
        self.assertEqual((output / "comparison.json").read_text(), "user replacement")

    def test_cli_output_cannot_overwrite_inputs(self):
        baseline = self.root / "comparison.json"
        current = self.root / "current.json"
        baseline.write_text(json.dumps(self.old))
        current.write_text(json.dumps(self.current))
        before = baseline.read_bytes(), current.read_bytes()
        result = subprocess.run([sys.executable, "-m", "workbench", "compare", "--baseline", str(baseline),
                                 "--current", str(current), "--output", str(self.root)],
                                cwd=ROOT, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(before, (baseline.read_bytes(), current.read_bytes()))


if __name__ == "__main__":
    unittest.main()
