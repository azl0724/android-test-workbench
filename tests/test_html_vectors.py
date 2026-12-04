import base64
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from html.parser import HTMLParser

from test_report import report
from workbench.business_html import render, case_results
from workbench.report import write_report


VECTORS = json.loads((Path(__file__).parent / "fixtures/html_acceptance_vectors.json").read_text())["html_vectors"]
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aS6kAAAAASUVORK5CYII=")


def adapted(vector):
    # Test-only mapping of explicitly synthetic verdicts, not a production producer.
    source = vector["input"]
    if "legacy_report" in source:
        return copy.deepcopy(source["legacy_report"])
    data = report()
    for key in ("package", "evidence_kind", "complete", "title", "app_text", "evidence"):
        if key in source:
            data[key] = copy.deepcopy(source[key])
    data["environment"] = {"version": source.get("app_version", "unknown"),
                           "model": source.get("device", "unknown")}
    for case in source.get("cases", []):
        row = copy.deepcopy(case)
        row.update(rule_id=case["id"], name=case["id"], status=case["verdict"], assertion_kind='business',
                   attempts=[{"status": case["verdict"]} for _ in range(case.get("attempts", 0))])
        data["validation"]["coverage"].append(row)
    data["exploration"]["coverage"] = [
        dict(item, label=item["control"], status=item["state"])
        for item in source.get("inventory", [])]
    return data


class Links(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.hrefs = []
        self.tags = []
        self.feed(text)
    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        if tag == "a":
            self.hrefs.append(dict(attrs)["href"])


class AcceptanceVectors(unittest.TestCase):
    def test_H01_unique_final_cases_repeat_invariant(self):
        data = adapted(VECTORS[0])
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); (root/"evidence").mkdir()
            (root/"evidence/assertion.png").write_bytes(PNG)
            for repeats in (2, 3, 8):
                data["validation"]["coverage"][0]["attempts"] = [{"status": "passed"}]*repeats
                before = copy.deepcopy(data)
                html = render(data, run_root=root)
                for expected in ("2/3 (66.7%)", "用例 6", "受阻 1", "未执行用例 1",
                                 "未知用例 1", "app", "insufficient_evidence", "False"):
                    self.assertIn(expected, html)
                for state in VECTORS[0]["expected"]["inventory_states"]:
                    self.assertIn(state, html)
                self.assertEqual(Links(html).hrefs, ["evidence/assertion.png"])
                self.assertEqual(data, before)

    def test_H02_no_denominator(self):
        html = render(adapted(VECTORS[1]))
        for text in ("无可判定用例", "受阻 1", "未执行用例 1", "未知用例 1"):
            self.assertIn(text, html)
        self.assertNotIn("100.0%", html)

    def test_H03_discovery_does_not_create_cases(self):
        html = render(adapted(VECTORS[2]))
        self.assertIn("用例 0", html)
        self.assertIn("无可判定用例", html)
        self.assertIn("operated", html)
        self.assertIn("discovered", html)

    def test_H04_actual_files_not_manifest_claims(self):
        data = adapted(VECTORS[3])
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)/"run"; root.mkdir(); (root/"evidence").mkdir()
            outside = Path(d)/"outside.png"; outside.write_bytes(PNG)
            (root/"evidence/ok.png").write_bytes(PNG)
            (root/"evidence/link-outside.png").symlink_to(outside)
            html = render(data, run_root=root)
            self.assertEqual(Links(html).hrefs, ["evidence/ok.png"])
            write_report(root, data, html_report=True)
            self.assertEqual(Links((root/"report.html").read_text()).hrefs, ["evidence/ok.png"])
            self.assertNotIn("script", Links(html).tags)
            self.assertIn("&lt;script&gt;fixture_only&lt;/script&gt;", html)
            self.assertIn("&lt;b&gt;测试文本 &amp; 引号 &quot;", html)
            self.assertEqual(html.count("missing_or_unsafe_evidence"), 5)
            self.assertEqual(Links(render(data)).hrefs, [])

    def test_H05_legacy_bytes(self):
        data = adapted(VECTORS[4]); before = copy.deepcopy(data)
        with tempfile.TemporaryDirectory() as d:
            old, new = Path(d)/"old", Path(d)/"new";old.mkdir();new.mkdir()
            write_report(old, data)
            write_report(new, data, html_report=True)
            for name in VECTORS[4]["expected"]["legacy_files_unchanged"]:
                self.assertEqual((old/name).read_bytes(), (new/name).read_bytes())
            self.assertTrue((new/"report.html").is_file())
            self.assertEqual(data, before)

    def test_no_final_mixed_and_conflicting_result_stay_unknown(self):
        for status, attempts in [(None, ["passed"]), ("mixed", ["passed", "failed"]),
                                 ("passed", ["failed", "passed"]), ("failed", []),
                                 ("not_run", ["passed"])]:
            row = dict(rule_id="case", attempts=[dict(status=s) for s in attempts])
            if status is not None: row["status"] = status
            self.assertEqual(case_results([row])[0]["status"], "unknown")

    def test_unique_id_duplicate_and_conflict(self):
        row = dict(rule_id="case", status="passed", attempts=[dict(status="passed")])
        self.assertEqual(len(case_results([row, copy.deepcopy(row)])), 1)
        conflicting = dict(row, status="failed", attempts=[dict(status="failed")])
        self.assertEqual(case_results([row, conflicting])[0]["status"], "unknown")
        self.assertEqual(case_results([dict(row, rule_id=None)])[0]["status"], "unknown")

    def test_evidence_symlink_directory_hardlink_encoding_and_fake_png(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)/"run";root.mkdir();(root/"evidence").mkdir()
            outside = Path(d)/"outside";outside.mkdir();(outside/"x.png").write_bytes(PNG)
            (root/"evidence/sub").symlink_to(outside, target_is_directory=True)
            os.link(outside/"x.png", root/"evidence/hard.png")
            (root/"evidence/fake.png").write_text("<script>no</script>")
            data = report();data["evidence"] = ["evidence/sub/x.png", "evidence/hard.png",
                "evidence/fake.png", "evidence/%2e%2e/x.png", "/evidence/x.png",
                "evidence//x.png", "evidence/x.png?url=https://example.invalid"]
            self.assertEqual(Links(render(data, run_root=root)).hrefs, [])

    def test_real_rule_producer_repeats_and_mixed(self):
        from workbench.rules import run_rules
        from unittest.mock import patch
        rules = [{"id": "case", "name": "case", "steps": [{"expect": {"text": "ok"}}]}]
        for outcomes, expected in [(["passed", "passed"], "passed"),
                                   (["passed", "failed"], "unknown")]:
            attempts = [dict(status=s, step=1, steps=["check"], evidence=[], expected="ok",
                             actual=s) for s in outcomes]
            with patch("workbench.rules._attempt", side_effect=attempts):
                data = run_rules(None, "dev.fixture", rules, repeats=2)
            self.assertEqual(case_results(data["coverage"])[0]["status"], expected)

    def test_symlink_evidence_root_and_unreferenced_file_never_link(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)/"run";root.mkdir()
            outside = Path(d)/"outside";outside.mkdir();(outside/"ok.png").write_bytes(PNG)
            (root/"evidence").symlink_to(outside, target_is_directory=True)
            data = report();data["evidence"] = ["evidence/ok.png"]
            self.assertEqual(Links(render(data, run_root=root)).hrefs, [])
            (root/"evidence").unlink();(root/"evidence").mkdir()
            (root/"evidence/unreferenced.png").write_bytes(PNG)
            self.assertEqual(Links(render(data, run_root=root)).hrefs, [])
