import json
from pathlib import Path
import tempfile
import unittest

from workbench.cli import Evidence, execute, parser
from workbench.rules import load_rules


class NoDevice:
    def __init__(self, package, serial=None):
        pass

    def __enter__(self):
        raise RuntimeError("Device unavailable")

    def __exit__(self, *exc):
        return False


class FunctionalCliTest(unittest.TestCase):
    def test_unavailable_device_creates_new_report_each_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = parser().parse_args(["run", "--package", "com.example.reader", "--output", tmp])
            code, old = execute(args, NoDevice)
            _, new = execute(args, NoDevice)
            self.assertEqual(code, 2)
            self.assertNotEqual(old, new)
            result = json.loads((old / "report.json").read_text(encoding="utf8"))
            self.assertEqual(result["issues"], [])
            self.assertEqual(result["errors"], ["Device unavailable"])
            for name in ("issues.md", "coverage.md"):
                self.assertTrue((old / name).is_file())

    def test_business_retest_rejects_different_rule_before_connecting(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / "report.json"
            p.write_text(json.dumps({"schema":1, "issues":[{"id":"R", "rule_id":"shelf.persist",
                                     "kind":"business_assertion"}], "rule_hashes":{"shelf.persist":"changed"}}))
            rules = Path(__file__).resolve().parents[1] / "examples" / "reader.json"
            self.assertEqual(len(load_rules(rules)), 1)
            args = parser().parse_args(["retest", "--report", str(p), "--issue", "R", "--rules", str(rules)])
            with self.assertRaisesRegex(ValueError, "rules"):
                execute(args, lambda *a, **kw: self.fail("no device should be opened"))

    def test_evidence_xml_redacted_and_missing_image_recorded(self):
        with tempfile.TemporaryDirectory() as temp:
            class Device:
                def screenshot(self):
                    return b"invalid"
            root = Path(temp)
            capture = Evidence(root, Device())
            files = capture("example", '<node password="true" text="secret"/>')
            self.assertEqual(len(files), 1)
            self.assertNotIn("secret", (root / files[0]).read_text(encoding="utf8"))
            self.assertEqual(len(capture.notes), 1)
