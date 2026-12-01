"""Regression cases supplied by independent Astra review of PILOT-001."""
import copy
import hashlib
import json
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from workbench.compare import compare_reports, load_report, write_comparison
from workbench.cli import fingerprint
from workbench.rules import run_rules

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "docs/acceptance/reader"


def report(name):
    return load_report(ARCHIVE / name / "report.json")


class ReviewTests(unittest.TestCase):
    def test_persistent_descriptor_metadata_failure_cli_leaves_no_artifacts(self):
        output = self.root / "persistent-output"
        receipt = self.root / "fault.json"
        code = '''
import json, os, sys
from pathlib import Path
from unittest.mock import patch
from workbench.cli import main
real_fstat, real_stat = os.fstat, os.stat
calls = 0
failed_fd = None
hits = []
def fstat(fd):
    global calls, failed_fd
    calls += 1
    if calls == 2:
        failed_fd = fd
    if fd == failed_fd:
        hits.append(["fstat", fd])
        raise OSError("persistent descriptor metadata failure")
    return real_fstat(fd)
def stat(path, *args, **kwargs):
    if isinstance(path, int) and path == failed_fd:
        hits.append(["stat", path])
        raise OSError("persistent descriptor metadata failure")
    return real_stat(path, *args, **kwargs)
with patch("workbench.compare.os.fstat", fstat), patch("workbench.compare.os.stat", stat):
    result = main(sys.argv[2:])
Path(sys.argv[1]).write_text(json.dumps(hits))
sys.exit(result)
'''
        result = subprocess.run([sys.executable, "-c", code, str(receipt), "compare",
                                 "--baseline", str(ARCHIVE / "buggy/report.json"),
                                 "--current", str(ARCHIVE / "fixed-help/report.json"),
                                 "--output", str(output)], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2, result.stderr)
        hits = json.loads(receipt.read_text())
        self.assertEqual([h[0] for h in hits], ["fstat", "stat"])
        self.assertEqual(hits[0][1], hits[1][1])
        self.assertEqual(list(output.iterdir()), [])

    def test_source_exit_must_agree_with_whole_retest_evidence(self):
        for name, wrong in (("fixed-help", 1), ("fixed-shelf", 1), ("crash-repeat", 0)):
            current = report(name)
            current["exit_code"] = wrong
            data, _ = self.cli(current)
            self.assertFalse(data["complete"])
            self.assertTrue(any("来源" in reason for reason in data["reasons"]))
            if name == "crash-repeat":
                self.assertEqual(data["outcome"], "reproduced")
                self.assertEqual(data["counts"]["failures"], 2)

    def test_complete_rule_traces_must_agree_but_failure_prefix_is_valid(self):
        current = report("fixed-shelf")
        attempt = current["validation"]["coverage"][0]["attempts"][0]
        attempt["step"] += 1
        attempt["steps"].append("应显示 text='Later'")
        data, _ = self.cli(current)
        self.assertFalse(data["complete"])
        self.assertTrue(any("轨迹" in reason for reason in data["reasons"]))
        # A failed old assertion can be a strict prefix of a complete passed run.
        current = report("fixed-shelf")
        current["validation"] = copy.deepcopy(report("buggy")["validation"])
        current["issues"] = copy.deepcopy(current["validation"]["issues"])
        current["exit_code"] = 1
        row = current["validation"]["coverage"][0]
        row["status"] = "mixed"
        attempt = row["attempts"][1]
        attempt.update(status="passed", step=attempt["step"] + 1)
        attempt["steps"].append("应显示 text='Later'")
        for issue in (current["issues"][0], current["validation"]["issues"][0]):
            issue["failures"] = 1
        data, _ = self.cli(current, expected=1)
        self.assertTrue(data["complete"])
        self.assertEqual(data["counts"], dict(total=2, valid=2, failures=1))

    def test_bad_coverage_row_preserves_unique_target_failure(self):
        current = report("crash-repeat")
        row = current["exploration"]["coverage"][0]
        row["status"] = "mixed"
        row["attempts"][1] = dict(status="blocked", step=1)
        current["exploration"]["summary"]["statuses"] = dict(reproduced=1, blocked=1)
        for issue in (current["issues"][0], current["exploration"]["issues"][0]):
            issue.update(observed=1, failures=1, occurrences=1)
        current["exploration"]["coverage"].append(None)
        data, _ = self.cli(current)
        self.assertEqual(data["counts"], dict(total=2, valid=1, failures=1))
        self.assertEqual(data["outcome"], "reproduced")
        self.assertFalse(any("来源" in reason for reason in data["reasons"]))

    def test_fstat_failure_cleans_owned_empty_file_not_replacement(self):
        import os
        data = compare_reports(report("buggy"), report("fixed-help"))
        original = os.fstat
        for replace in (False, True):
            output = self.root / ("replace" if replace else "empty")
            calls = 0
            def broken(fd):
                nonlocal calls
                calls += 1
                if calls == 2:
                    if replace:
                        path = output / "comparison.md"
                        # The final name is not visible during staged metadata
                        # lookup. A concurrent user's final file must survive.
                        path.write_text("user replacement")
                    raise OSError("first fstat on second exclusive file failed")
                return original(fd)
            with patch("workbench.compare.os.fstat", broken), self.assertRaisesRegex(OSError, "first fstat"):
                write_comparison(output, data)
            self.assertEqual(sorted(p.name for p in output.iterdir()), ["comparison.md"] if replace else [])
            if replace:
                self.assertEqual((output / "comparison.md").read_text(), "user replacement")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.counter = 0

    def cli(self, current, expected=2, old=None):
        self.counter += 1
        folder = self.root / str(self.counter)
        folder.mkdir()
        inputs = folder / "baseline.json", folder / "current.json"
        for path, value in zip(inputs, (old or report("buggy"), current)):
            path.write_text(json.dumps(value), encoding="utf-8")
        before = [hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs]
        output = folder / "output"
        result = subprocess.run([sys.executable, "-m", "workbench", "compare", "--baseline", str(inputs[0]),
                                 "--current", str(inputs[1]), "--output", str(output)],
                                cwd=ROOT, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        self.assertEqual(before, [hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs])
        self.assertNotIn("Traceback", result.stderr)
        if not (output / "comparison.json").exists():
            return None, ""
        return json.loads((output / "comparison.json").read_text()), (output / "comparison.md").read_text()

    def test_operation_must_agree_with_target_and_final_assertion(self):
        for op in ("expect_absent", "tap", [], {}):
            current = report("fixed-shelf")
            current["validation"]["coverage"][0]["attempts"][0]["operation"] = op
            data, _ = self.cli(current)
            self.assertIsNotNone(data)
            self.assertFalse(data["complete"])
        current = report("fixed-shelf")
        a = current["validation"]["coverage"][0]["attempts"][0]
        a.update(step=11, operation="tap")
        a["steps"].append("点击 text='Later'")
        self.cli(current)

    def test_source_exit_two_and_environment_package_conflicts(self):
        for name in ("fixed-help", "crash-repeat"):
            for key in ("exit_code", "environment"):
                current = report(name)
                if key == "exit_code":
                    current[key] = 2
                else:
                    current[key]["package"] = "other.package"
                data, _ = self.cli(current)
                self.assertFalse(data["complete"])
                if name == "crash-repeat":
                    self.assertEqual(data["outcome"], "reproduced")
                    self.assertEqual(data["counts"]["failures"], 2)

    def test_help_nested_failure_already_fixed(self):
        current = report("fixed-help")
        current["exploration"]["issues"] = [report("buggy")["issues"][0]]
        data, _ = self.cli(current)
        self.assertTrue(any("镜像" in reason for reason in data["reasons"]))

    def test_real_rule_engine_two_assertions_do_not_pollute_target(self):
        rule = dict(id="two", name="two assertions", timeout=0,
                    steps=[{"expect": {"text": "A"}}, {"expect": {"text": "B"}}])

        class Device:
            def __init__(self, mixed):
                self.round = 0
                self.mixed = mixed

            def restart(self):
                self.round += 1

            def source(self):
                text = "A" if self.mixed and self.round == 2 else "Other"
                return '<node package="example.reader" text="' + text + '"/>'

        baseline_result = run_rules(Device(False), "example.reader", [rule], repeats=2)
        current_result = run_rules(Device(True), "example.reader", [rule], repeats=2)
        old = dict(schema=1, package="example.reader", started_at="baseline", environment={"version": "v1"},
                   mode="run", issues=baseline_result["issues"], validation=baseline_result,
                   exploration={"coverage": [], "issues": []}, rule_hashes={"two": fingerprint(rule)}, errors=[])
        current = copy.deepcopy(old)
        current.update(mode="retest", baseline={"issue": "rule:two:1", "started_at": "baseline", "version": "v1"},
                       validation=current_result, issues=current_result["issues"], exit_code=1)
        data, _ = self.cli(current, expected=1, old=old)
        self.assertEqual(data["counts"], dict(total=2, valid=2, failures=1))
        self.assertTrue(data["complete"])
        self.assertEqual(data["outcome"], "reproduced")

        class LaterFailure(Device):
            def source(self):
                return '<node package="example.reader" text="A"/>'

        later = run_rules(LaterFailure(True), "example.reader", [rule], repeats=2)
        current.update(validation=later, issues=later["issues"])
        data, _ = self.cli(current, expected=2, old=old)
        self.assertEqual(data["counts"], dict(total=2, valid=2, failures=0))
        self.assertFalse(any("来源" in reason for reason in data["reasons"]))

    def test_extra_coverage_preserves_unambiguous_failure(self):
        current = report("crash-repeat")
        row = current["exploration"]["coverage"][0]
        row["status"] = "mixed"
        row["attempts"][1] = dict(status="blocked", step=1)
        current["exploration"]["summary"]["statuses"] = dict(reproduced=1, blocked=1)
        for issue in (current["issues"][0], current["exploration"]["issues"][0]):
            issue.update(observed=1, failures=1, occurrences=1)
        current["exploration"]["coverage"].append(dict(path=[], status="blocked", attempts=[]))
        data, _ = self.cli(current)
        self.assertEqual(data["counts"], dict(total=2, valid=1, failures=1))
        self.assertEqual(data["outcome"], "reproduced")

    def test_malformed_business_operation_preserves_other_failure(self):
        current = report("fixed-shelf")
        current["validation"] = copy.deepcopy(report("buggy")["validation"])
        current["issues"] = copy.deepcopy(current["validation"]["issues"])
        current["validation"]["coverage"][0]["attempts"][1]["operation"] = []
        data, _ = self.cli(current)
        self.assertIsNotNone(data)
        self.assertEqual(data["outcome"], "reproduced")
        self.assertEqual(data["counts"]["failures"], 1)

    def test_system_id_and_counter_types_and_occurrences(self):
        current = report("crash-repeat")
        for issue in (current["issues"][0], current["exploration"]["issues"][0]):
            issue["id"] = "UI-other"
        self.cli(current)
        current = report("crash-repeat")
        for issue in (current["issues"][0], current["exploration"]["issues"][0]):
            issue["occurrences"] = 0
        data, _ = self.cli(current)
        self.assertEqual(data["counts"]["failures"], 2)
        current = report("fixed-help")
        current["exploration"]["coverage"][0]["attempts"] = current["exploration"]["coverage"][0]["attempts"][:1]
        current["exploration"]["limits"]["repeats"] = 1
        current["exploration"]["summary"] = dict(attempts=1, statuses={"not_observed": True})
        self.cli(current)

    def test_protected_trees_preflight_before_any_mkdir(self):
        data = compare_reports(report("buggy"), report("fixed-help"))
        for path in (ROOT / "references/new-comparison", ROOT / "docs/acceptance/reader/new-comparison"):
            with patch.object(Path, "mkdir") as mkdir:
                with self.assertRaises(ValueError):
                    write_comparison(path, data)
                mkdir.assert_not_called()

    def test_partial_second_write_cleanup_and_preexisting_file(self):
        data = compare_reports(report("buggy"), report("fixed-help"))
        file = self.root / "file"
        file.write_text("keep")
        with self.assertRaises((ValueError, OSError)):
            write_comparison(file, data)
        self.assertEqual(file.read_text(), "keep")
        output = self.root / "output"
        original = Path.open

        class BrokenStream:
            def __init__(self, stream): self.stream = stream
            def fileno(self): return self.stream.fileno()
            def __enter__(self): return self
            def __exit__(self, *args): self.stream.close()
            def close(self): self.stream.close()
            def write(self, body):
                self.stream.write("partial")
                raise OSError("second write failed")

        def open_file(path, *args, **kwargs):
            stream = original(path, *args, **kwargs)
            return BrokenStream(stream) if path.name == "comparison.md" else stream

        with patch.object(Path, "open", open_file), self.assertRaises(OSError):
            write_comparison(output, data)
        self.assertEqual(list(output.iterdir()), [])
        # Failure at context entry leaves an empty file unless ownership is
        # recorded immediately after exclusive creation, before __enter__.
        def fail_enter(self):
            raise OSError("second enter failed")
        with patch.object(BrokenStream, "__enter__", fail_enter), patch.object(Path, "open", open_file):
            with self.assertRaises(OSError):
                write_comparison(output, data)
        self.assertEqual(list(output.iterdir()), [])

    def test_markdown_independent_labels_scope_and_identity(self):
        paths = [ARCHIVE / name / "report.json" for name in ("buggy", "fixed-shelf", "fixed-help", "crash-repeat")]
        before = [hashlib.sha256(path.read_bytes()).hexdigest() for path in paths]
        old_ids = {issue["id"] for issue in report("buggy")["issues"]}
        for name, label, code in (("fixed-shelf", "同规则本轮验证通过", 0),
                                  ("fixed-help", "本轮未观察到原异常", 0), ("crash-repeat", "本轮仍复现", 1)):
            current = report(name)
            data, md = self.cli(current, expected=code)
            self.assertIn(current["baseline"]["issue"], md)
            self.assertIn(label, md)
            self.assertIn("完整性：完整", md)
            self.assertIn("本轮未复测", md)
            self.assertEqual(md.count("## 旧问题范围\n"), 1)
            self.assertEqual(md.count("## 判定与逐次证据\n"), 1)
            section = md.split("## 旧问题范围\n", 1)[1].split("## 判定与逐次证据\n", 1)[0]
            rows = [line for line in section.splitlines() if line.strip()]
            self.assertEqual(len(rows), len(old_ids))
            seen = set()
            for line in rows:
                match = re.fullmatch(r"- ` ([^`]+) ` · .+ · ` ([^`]+) `", line)
                self.assertIsNotNone(match, line)
                issue_id, actual_label = match.groups()
                self.assertNotIn(issue_id, seen)
                seen.add(issue_id)
                expected_label = label if issue_id == current["baseline"]["issue"] else "本轮未复测"
                self.assertEqual(actual_label, expected_label, f"{name}: {issue_id}")
            self.assertEqual(seen, old_ids)
            self.assertIn("总尝试 2 / 有效 2 / 失败 " + str(data["counts"]["failures"]), md)
            if name == "fixed-shelf":
                self.assertIn(current["rule_hashes"]["auto.library-persistence"], md)
            else:
                self.assertIn("Help", md)
        self.assertEqual(before, [hashlib.sha256(path.read_bytes()).hexdigest() for path in paths])

    def test_deep_json_is_clean_exit_two(self):
        bad = self.root / "deep.json"
        bad.write_text('[' * 2000 + '0' + ']' * 2000)
        result = subprocess.run([sys.executable, "-m", "workbench", "compare", "--baseline", str(bad),
                                 "--current", str(ARCHIVE / "fixed-help/report.json"),
                                 "--output", str(self.root / "out")], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("Traceback", result.stderr)
