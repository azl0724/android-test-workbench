"""Host-only formal-entry regressions for PR #14; no Android connection."""
import json
import os
import copy
import shutil
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_explore import Device, tree, PKG
from test_functional_cli import NoDevice
from workbench.cli import execute, parser
from workbench.business_html import render, projected_rules
from workbench.report import write_report


class HostDevice(Device):
    metadata = {"source": "synthetic-host"}

    def __init__(self, package, serial=None):
        super().__init__({"home": tree("Home", ("Help", {})),
                          "help": tree("Book details")}, {("home", "Help"): "help"})

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def back(self):
        self.page = "home"

    def screenshot(self):
        return b"\x89PNG\r\n\x1a\nsynthetic"


class HTMLReviewTests(unittest.TestCase):
    def run_cli(self, root, *options, factory=HostDevice):
        args = parser().parse_args(["run", "--package", PKG, "--output", str(root),
                                   "--html-report", *options])
        code, folder = execute(args, device_factory=factory)
        return code, folder, json.loads((folder / "report.json").read_text()), (folder / "report.html").read_text()

    def test_generated_navigation_replay_and_handwritten_nav_assertion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            _, first, _, _ = self.run_cli(root)
            rules = json.loads((first / "suggested-rules.json").read_text())["rules"]
            self.assertEqual(len(rules), 1)
            code, folder, data, html = self.run_cli(root, "--rules", str(first / "suggested-rules.json"), "--repeats", "2")
            md = (folder / "coverage.md").read_text()
            self.assertIn("执行 0 条业务规则", md)
            self.assertIn("尝试次数：2", md)
            self.assertEqual(code, 0)
            self.assertEqual([a["status"] for a in data["validation"]["coverage"][0]["attempts"]], ["passed"] * 2)
            self.assertIn("无可判定用例", html)
            self.assertIn("导航尝试 2", html)
            incomplete = copy.deepcopy(data)
            del incomplete["rule_classifications"]
            old_nav = copy.deepcopy(incomplete)
            old_nav.pop("rule_hashes")
            old_nav["exploration"].pop("suggested_rules",None)
            old_nav["validation"].pop("execution_started")
            old_nav["validation"]["coverage"][0].pop("rule_hash")
            for subset, heading in ((incomplete,"分类待定"),(old_nav,"自动导航回放")):
                out=root/heading
                out.mkdir()
                write_report(out,subset,html_report=True)
                md=(out/"coverage.md").read_text()
                self.assertIn("执行 0 条业务规则",md)
                self.assertIn("## "+heading,md)
                self.assertIn("尝试次数：2",md)
                self.assertIn("无可判定用例",(out/"report.html").read_text())
            before = copy.deepcopy(data)
            self.assertIn("无可判定用例", render(data))
            bad = copy.deepcopy(data)
            bad["rule_hashes"][rules[0]["id"]] = "mismatched-definition"
            self.assertIn("无可判定用例", render(bad))
            self.assertIn("classification_unverified", render(bad))
            # Retest has no new exploration suggestions; exact configured definition still binds.
            replay = copy.deepcopy(data)
            replay["exploration"] = {}
            self.assertIn("无可判定用例", render(replay, rule_definitions=rules))
            self.assertEqual(data, before)
            # Same generated ID, but modified actual assertion: not navigation provenance.
            rules[0]["steps"][-1] = {"expect_absent": {"text": "Missing"}}
            custom = root / "manual.json"
            custom.write_text(json.dumps({"rules": rules}))
            code, folder, _, html = self.run_cli(root, "--rules", str(custom), "--repeats", "2")
            self.assertIn("执行 1 条业务规则", (folder/"coverage.md").read_text())
            self.assertEqual(code, 0)
            self.assertIn("1/1 (100.0%)", html)
            self.assertIn("导航尝试 0", html)

            generated = json.loads((first / "suggested-rules.json").read_text())["rules"]
            rules[0]["id"] = "manual.control"
            custom.write_text(json.dumps({"rules": generated + rules}))
            _, folder, both, html = self.run_cli(root,"--rules",str(custom),"--repeats","2")
            self.assertIn("导航尝试 2",html)
            self.assertIn("1/1 (100.0%)",html)
            self.assertIn("执行 1 条业务规则",(folder/"coverage.md").read_text())
            del both["rule_classifications"]
            out=root/"both-incomplete"; out.mkdir()
            write_report(out,both,html_report=True)
            md=(out/"coverage.md").read_text()
            self.assertIn("执行 0 条业务规则",md)
            self.assertIn("尝试次数：4",md)
            self.assertIn("无可判定用例",(out/"report.html").read_text())

    def test_same_identity_business_and_navigation_not_counted_in_either_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rulefile = root / "manual.json"
            rulefile.write_text(json.dumps({"rules": [{"id": "manual.control", "name": "control",
                "steps": [{"expect": {"text": "Home"}}]}]}))
            _, _, original, _ = self.run_cli(root, "--rules", str(rulefile))
            for modern in (True, False):
                for reverse in (True, False):
                    data = copy.deepcopy(original)
                    rows = data["validation"]["coverage"]
                    row, = rows
                    if not modern:
                        for k in ("rule_hashes", "rule_classifications"):
                            data.pop(k)
                        row.pop("rule_hash")
                        data["validation"].pop("execution_started")
                        data["exploration"].pop("suggested_rules", None)
                    duplicate = copy.deepcopy(row)
                    duplicate["assertion_kind"] = "navigation_reachability"
                    for attempt in duplicate["attempts"]:
                        attempt["assertion_kind"] = "navigation_reachability"
                    rows.insert(0 if reverse else 1, duplicate)
                    before = copy.deepcopy(data)
                    out = root / f"{modern}-{reverse}"
                    out.mkdir()
                    write_report(out, data, html_report=True)
                    md = (out / "coverage.md").read_text()
                    self.assertIn("执行 0 条业务规则", md)
                    self.assertIn("分类待定", md)
                    self.assertIn("无可判定用例", (out / "report.html").read_text())
                    self.assertEqual(data, before)

    def test_navigation_slot_matrix(self):
        from workbench.cli import main
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, first, _, _ = self.run_cli(root)
            code, _, baseline, _ = self.run_cli(root, "--rules",str(first/"suggested-rules.json"),"--repeats","1")
            self.assertEqual(code,0)
            for mode in ("healthy","duplicate","conflict","outcome","split_duplicate","split_conflict","split_outcome"):
                with self.subTest(mode=mode):
                    data = copy.deepcopy(baseline)
                    row, = data["validation"]["coverage"]
                    self.assertEqual(row["assertion_kind"],"navigation_reachability")
                    self.assertEqual(row["rule_hash"],data["rule_hashes"][row["rule_id"]])
                    attempt, = row["attempts"]
                    self.assertEqual(attempt["attempt"],1)
                    conflict = mode.endswith(("conflict","outcome"))
                    if mode != "healthy":
                        if conflict:
                            attempt["actual"]="first observation"
                        other = copy.deepcopy(attempt)
                        if conflict:
                            other["actual"]="other observation"
                        if mode.endswith("outcome"):
                            other["status"]="failed"
                        if mode.startswith("split_"):
                            data["validation"]["coverage"].append(dict(row,attempts=[other],status=other["status"]))
                        else:
                            row["attempts"].append(other)
                    raw=copy.deepcopy(data)
                    out = root/mode
                    out.mkdir()
                    write_report(out,data,html_report=True)
                    md = (out/"coverage.md").read_text()
                    html = (out/"report.html").read_bytes()
                    (out/"report.html").unlink()
                    self.assertEqual(main(["report",str(out/"report.json")]),0)
                    self.assertEqual((out/"report.html").read_bytes(),html)
                    self.assertEqual(json.loads((out/"report.json").read_bytes()),raw)
                    count = int(not conflict)
                    self.assertIn(f"尝试次数：{count}。",md.split("自动导航回放",1)[1].split("## ",1)[0])
                    self.assertIn(f"导航尝试 {count}；",html.decode())
                    self.assertIn("执行 0 条业务规则",md)
                    self.assertIn("；用例 0，通过 0，失败 0",html.decode())
                    self.assertIn("未知用例 0；",html.decode())
                    pending=html.decode().split("类型待定尝试",1)[1].split("</tbody>",1)[0]
                    self.assertEqual(pending.count("<tr><td>"),int(conflict))
                    if conflict:
                        self.assertIn("first observation",pending)
                        self.assertIn("first observation",md)
                    self.assertIn("无可判定用例",html.decode())
                    if not count:
                        for report in (md,html.decode()):
                            self.assertIn("other observation",report)
                            self.assertIn("同一尝试身份的记录冲突",report)

    def test_rule_verdict_matrix(self):
        from workbench.cli import main
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "rules.json"
            path.write_text(json.dumps({"rules":[{"id":"manual.control","name":"control",
                "steps":[{"expect":{"text":"Home"}}]}]}))
            code, _, baseline, _ = self.run_cli(root, "--rules", str(path))
            self.assertEqual(code, 0)
            for mode in ("healthy","no_attempt","business_nav","exact_duplicate",
                         "contradictory_outcome","same_slot_different_observation","marked_not_run",
                         "modern_missing_id_conflict"):
                with self.subTest(mode=mode):
                    data = copy.deepcopy(baseline)
                    rows = data["validation"]["coverage"]
                    row, = rows
                    attempts = row["attempts"]
                    if mode == "no_attempt":
                        attempts.clear()
                    elif mode == "marked_not_run":
                        attempts[0]["status"] = "not_run"
                    elif mode == "modern_missing_id_conflict":
                        self.assertTrue(row["rule_hash"])
                        attempts[0].pop("attempt")
                        attempts[0]["actual"] = "first observation"
                        attempts.append(dict(attempts[0],actual="second observation"))
                    elif mode == "same_slot_different_observation":
                        attempts.append(dict(attempts[0], actual="other observation"))
                    elif mode != "healthy":
                        duplicate = copy.deepcopy(row)
                        rows.append(duplicate)
                        if mode == "business_nav":
                            duplicate["assertion_kind"] = "navigation_reachability"
                        elif mode == "contradictory_outcome":
                            duplicate["status"] = duplicate["attempts"][0]["status"] = "failed"
                    original = copy.deepcopy(data)
                    out = root / mode
                    out.mkdir()
                    write_report(out, data, html_report=True)
                    self.assertEqual(data, original)
                    self.assertEqual(json.loads((out/"report.json").read_bytes()), original)
                    html = (out/"report.html").read_bytes()
                    (out/"report.html").unlink()
                    self.assertEqual(main(["report",str(out/"report.json")]),0)
                    self.assertEqual((out/"report.html").read_bytes(), html)
                    passed = mode in ("healthy","exact_duplicate")
                    self.assertIn("1/1 (100.0%)" if passed else "无可判定用例",html.decode())
                    summary, details = (out/"coverage.md").read_text().split("## 业务功能验证", 1)
                    self.assertEqual("验证通过" in summary, passed)
                    if mode == "modern_missing_id_conflict":
                        for report in (details,html.decode()):
                            for token in ("编号待定","first observation","second observation"):
                                self.assertIn(token,report)
                        self.assertIn("业务尝试 0",html.decode())
                    if mode == "same_slot_different_observation":
                        self.assertIn("other observation", details)
                        self.assertIn("conflicting_attempt_identity", details)
                    if passed:
                        self.assertEqual(details.count("规则 ` manual.control `"), 1)
                        self.assertIn("执行 1 条业务规则", summary)
                        self.assertIn("验证通过 ` 1 条", summary)

    def test_configured_difference_does_not_duplicate_coverage_or_change_input(self):
        data = {"rule_hashes": {"done": "a", "missing": "b"}, "validation": {"execution_started": False, "coverage": [
            {"rule_id": "done", "status": "passed", "attempts": [{"status": "passed"}]}]}}
        before = copy.deepcopy(data)
        rows = projected_rules(data)
        self.assertEqual([r["rule_id"] for r in rows], ["done", "missing"])
        self.assertEqual(rows[1]["status"], "not_run")
        self.assertEqual(data, before)

    def test_no_directory_flag_keeps_formal_report_and_exit(self):
        class MissingDirectoryFlag:
            def __getattr__(self, name):
                if name == "O_DIRECTORY":
                    raise AttributeError(name)
                return getattr(os, name)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            # A real failed rule causes Evidence to create and reference a PNG.
            rules = root / "rules.json"
            rules.write_text(json.dumps({"rules": [{"id": "assertion", "name": "assertion", "timeout": 0,
                                                    "steps": [{"expect": {"text": "Missing"}}]}]}))
            with patch("workbench.business_html.os", MissingDirectoryFlag()):
                code, folder, data, html = self.run_cli(root, "--rules", str(rules))
            self.assertEqual(code, 1)
            self.assertEqual(data["exit_code"], 1)
            self.assertEqual({p.name for p in folder.iterdir()} - {"evidence", "suggested-rules.json"},
                             {"report.json", "report.html", "coverage.md", "issues.md"})
            self.assertIn("platform_safe_evidence_open_unavailable", html)
            self.assertNotIn('<a href=', html)
            legacy = root / "legacy"
            legacy.mkdir()
            shutil.copytree(folder / "evidence", legacy / "evidence")
            write_report(legacy, data)
            for name in ("report.json", "coverage.md", "issues.md"):
                self.assertEqual((legacy / name).read_bytes(), (folder / name).read_bytes())

    def test_startup_failure_lists_configured_unexecuted_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            rules = root / "rules.json"
            rules.write_text(json.dumps({"rules": [{"id": "configured-only", "name": "Configured", "steps": [
                {"expect": {"text": "Home"}}]}]}))
            code, _, data, html = self.run_cli(root, "--rules", str(rules), factory=NoDevice)
            self.assertEqual(code, 2)
            self.assertEqual(data["validation"]["coverage"], [])
            self.assertIn("configured-only", data["rule_hashes"])
            self.assertIn("configured-only", html)
            self.assertIn("未执行用例 1", html)
            self.assertIn("configured_rule_without_coverage", html)
            self.assertIn("无可判定用例", html)
