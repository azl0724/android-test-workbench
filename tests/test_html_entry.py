import copy
import json
from html.parser import HTMLParser
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_report import report
from workbench.business_html import render
from workbench.cli import parser, execute
from workbench.report import write_report


class HTMLContractTests(unittest.TestCase):
    def test_unknown_not_run_and_discovery_are_not_business_passes(self):
        data = report()
        data["exploration"]["pages"] = [{"id": "H", "title": "Home", "path": []}]
        data["exploration"]["coverage"] = [{"status": "operated", "label": "Open"}]
        data["validation"]["coverage"] = [
            {"rule_id": "unknown", "status": "unknown", "attempts": [{"status": "unknown"}]},
            {"rule_id": "not-run", "status": "not_run", "attempts": []},
            {"rule_id": "blocked", "status": "blocked", "attempts": [{"status": "blocked"}]},
        ]
        before = copy.deepcopy(data)
        html = render(data)
        for text in ["无可判定用例", "unknown", "not-run", "受阻 1",
                     "未知用例 1", "未执行用例 1", "Home", "operated"]:
            self.assertIn(text, html)
        self.assertEqual(data, before)

    def test_external_images_are_neither_loaded_nor_claimed_present(self):
        data = report()
        data["evidence_notes"] = ["https://example.invalid/private.png"]
        data["errors"] = ["</p><img src='https://example.invalid/x'><script>x</script>"]
        tags = []
        class Tags(HTMLParser):
            def handle_starttag(self, tag, attrs):
                tags.append((tag, dict(attrs)))
        html = render(data)
        Tags().feed(html)
        self.assertFalse(any(t in {"img", "script", "iframe", "a", "link"} for t, _ in tags))
        self.assertIn("截图内容未核验／未展示", html)
        self.assertIn("转义不是脱敏", html)
        self.assertIn("不独立核验回执真实性", html)

    def test_opt_in_preserves_original_files_byte_for_byte(self):
        data = report()
        with tempfile.TemporaryDirectory() as d:
            old, new = Path(d)/"old", Path(d)/"new"
            old.mkdir(); new.mkdir()
            write_report(old, data)
            write_report(new, data, html_report=True)
            self.assertEqual({p.name for p in old.iterdir()},
                             {"report.json", "coverage.md", "issues.md"})
            for p in old.iterdir():
                self.assertEqual(p.read_bytes(), (new/p.name).read_bytes())
            self.assertTrue((new/"report.html").is_file())

    def test_render_error_publishes_no_partial_report(self):
        with tempfile.TemporaryDirectory() as d:
            with patch("workbench.business_html.render", side_effect=ValueError("bad input")):
                with self.assertRaises(ValueError):
                    write_report(d, report(), html_report=True)
            self.assertEqual(list(Path(d).iterdir()), [])

    def test_html_write_failure_rolls_back_report_set(self):
        original = Path.open
        def failing(path, *args, **kwargs):
            if path.name == "report.html":
                raise OSError("synthetic write failure")
            return original(path, *args, **kwargs)
        with tempfile.TemporaryDirectory() as d, patch.object(Path, "open", failing):
            with self.assertRaises(OSError):
                write_report(d, report(), html_report=True)
            self.assertEqual(list(Path(d).iterdir()), [])

    def test_cli_defaults_and_retest_option(self):
        args = parser().parse_args(["run", "--package", "dev.fixture"])
        self.assertFalse(args.html_report)
        self.assertEqual((args.max_pages,args.max_depth,args.max_actions), (12,3,40))
        args = parser().parse_args(["retest", "--report", "old.json", "--issue", "x", "--html-report"])
        self.assertTrue(args.html_report)

    def test_formal_run_entry_with_host_only_failure(self):
        def no_device(*args, **kwargs):
            raise RuntimeError("synthetic host-only error")
        with tempfile.TemporaryDirectory() as d:
            args = parser().parse_args(["run", "--package", "dev.fixture",
                                       "--html-report", "--output", d])
            result = execute(args, device_factory=no_device)
            files = list(Path(d).rglob("report.json"))
            self.assertEqual(len(files), 1)
            data = json.loads(files[0].read_text())
            self.assertIn("synthetic host-only error", str(data["errors"]))
            self.assertTrue(files[0].with_suffix(".html").is_file())
            self.assertEqual(result[0], 2)
