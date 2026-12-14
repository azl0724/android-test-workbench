import json
import tempfile
import unittest
from pathlib import Path

from workbench.report import write_report


def report():
    return dict(schema=1, package="dev.reader", mode="run", started_at="2026-11-30T12:00:00Z",
                finished_at="2026-11-30T12:02:00Z",
                environment={"version": "1.4", "model": "TestPhone", "android_version": "12"},
                exploration={"pages": [], "coverage": [], "issues": []},
                validation={"coverage": [], "issues": []}, issues=[], errors=[])


class ReportTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def read(self, name):
        return (self.root / name).read_text(encoding="utf-8")

    def test_nothing_executed_is_explicit_and_json_roundtrips(self):
        data = report()
        data["errors"] = ["No connected devices"]
        write_report(self.root, data)
        self.assertEqual(json.loads(self.read("report.json")), data)
        self.assertIn("没有业务规则得到验证", self.read("coverage.md"))
        self.assertIn("No connected devices", self.read("issues.md"))
        self.assertIn("0 个问题", self.read("issues.md"))
        self.assertIn("实际验证的范围", self.read("issues.md"))
        self.assertFalse((self.root/"observed-home.html").exists())

    def test_issues_contain_ordered_steps_repro_frequency_and_safe_evidence(self):
        data = report()
        data["mode"] = "retest"
        data["baseline"] = {"issue": "shelf", "started_at": "baseline timestamp"}
        (self.root / "evidence").mkdir()
        for name in ("bad(1).png", "树.xml"):
            (self.root / "evidence" / name).touch()
        file_refs = ["evidence/bad(1).png", "evidence/树.xml", "../steal.xml",
                     "evidence/../../outside.png", "https://somewhere.example/auth.png",
                     "evidence/absent.png"]
        data["issues"] = [dict(id="I", title="Lost book", kind="business_assertion",
                               rule_id="shelf", severity="高", expected="Atlas", actual="Empty",
                               attempts=3, failures=1, observed=2, evidence=file_refs, steps=["Save", "Restart"])]
        data["validation"]["coverage"] = [dict(rule_id="shelf", name="Library", status="mixed",
            attempts=[dict(status="failed", step=2, actual="Library empty", steps=["Save", "Restart"]),
                      dict(status="passed", step=2), dict(status="blocked", reason="Permissions")])]
        write_report(self.root, data)
        issues = self.read("issues.md")
        for value in ("TestPhone", "1.4", "Android", "baseline timestamp", "1/2 次有效观察",
                      "总运行 3 次", "1. \x60 Save \x60", "2. \x60 Restart \x60", "Atlas", "Empty", "Permissions",
                      "evidence/bad%281%29.png", "evidence/%E6%A0%91.xml"):
            self.assertIn(value, issues)
        for value in ("steal.xml", "outside.png", "absent.png", "somewhere.example"):
            self.assertNotIn(value, issues)
        self.assertIn("Library empty", self.read("coverage.md"))

    def test_render_navigation_without_treating_exploration_as_validation(self):
        data = report()
        path = [{"tap": {"text": "Books"}}, {"scroll": "down"}]
        data["exploration"] = dict(pages=[dict(id="p", title="Library", path=path)],
                                   coverage=[dict(page="p", status="blocked", label="Login", path=path,
                                                  reason="无测试账号")], limits={"max_depth": 3})
        write_report(self.root, data)
        coverage = self.read("coverage.md")
        for value in ("页面状态", "Library", "Books", "向下", "受阻", "无测试账号", "深度上限", "没有业务规则得到验证"):
            self.assertIn(value, coverage)

    def test_dynamic_titles_cannot_insert_newline_html_or_markdown_links(self):
        data = report()
        payload = "bad\x60\x60\n## fake\n[click](https://attacker) <img> \u202esafe"
        data["issues"] = [dict(id="id", title=payload, kind="app_error", path=[])]
        write_report(self.root, data)
        md = self.read("issues.md")
        self.assertNotIn("\n## fake", md)
        self.assertNotIn("\u202e", md)
        self.assertIn("### \x60\x60\x60 bad\x60\x60 ## fake [click](https://attacker) <img> safe \x60\x60\x60", md)

    def test_existing_results_are_untouched(self):
        write_report(self.root, report())
        original = self.read("report.json")
        with self.assertRaises(ValueError):
            write_report(self.root, dict(report(), package="other"))
        self.assertEqual(original, self.read("report.json"))

    def test_optional_html_full_keeps_original_reports(self):
        from unittest.mock import patch
        data=report()
        data['errors']=['work-first']
        data['observed_trace']=dict(events=[],session='a'*64)
        with patch('workbench.observed_html.render',side_effect=OSError('private diagnostic')):
            write_report(self.root,data)
        self.assertEqual(json.loads(self.read('report.json')),data)
        self.assertIn('work-first',self.read('issues.md'))
        self.assertNotIn('](observed-home.html)',self.read('coverage.md'))
        self.assertNotIn('private diagnostic',self.read('report-errors.json'))
        self.assertFalse((self.root/'observed-home.html').exists())

    def test_derived_short_write_and_index_failure_leave_core_byte_identical(self):
        import errno
        from unittest.mock import patch
        data=report()
        data['exit_code']=1
        data['errors']=['original-fact']
        data['observed_trace']=dict(events=[],session='a'*64)
        original=Path.write_text
        for phase in ('observed_html','coverage_link'):
            folder=self.root/phase
            folder.mkdir()
            def short_write(path,body,*args,**kwargs):
                if path.name==('observed-home.html' if phase=='observed_html' else 'coverage.md'):
                    original(path,body[:16],*args,**kwargs)
                    raise OSError(errno.ENOSPC,'private-path-sentinel')
                return original(path,body,*args,**kwargs)
            with patch.object(Path,'write_text',short_write):
                write_report(folder,data)
            self.assertEqual(json.loads((folder/'report.json').read_bytes()),data)
            self.assertEqual(json.loads((folder/'report-errors.json').read_bytes()),
                             [{'phase':phase,'type':'OSError'}])
            self.assertNotIn('](observed-home.html)',(folder/'coverage.md').read_text())
            self.assertEqual((folder/'observed-home.html').exists(),phase=='coverage_link')
            if phase=='coverage_link':
                self.assertTrue((folder/'observed-home.html').read_text().endswith('</body></html>\n'))
        for name in ('report.json','issues.md','coverage.md'):
            self.assertEqual((self.root/'observed_html'/name).read_bytes(),
                             (self.root/'coverage_link'/name).read_bytes())

    def test_missing_directory_and_preexisting_user_files(self):
        with self.assertRaises(FileNotFoundError):
            write_report(self.root / "missing", report())
        private = self.root / "mine.txt"
        private.write_text("unchanged", encoding="utf-8")
        with self.assertRaises(ValueError):
            write_report(self.root, report())
        self.assertEqual(private.read_text(encoding="utf-8"), "unchanged")

    def test_derived_diagnostic_channels_fail_independently(self):
        import contextlib, io
        from unittest.mock import patch
        from workbench.cli import main
        from workbench import report as writer
        # Exercise the CLI result boundary with real report files. Only the
        # completed task result, failing output sinks and argv are fixtures.
        data=report()|dict(exit_code=1, observed_trace=dict(events=[],session='a'*64))
        for sidecar,stderr in ((True,False),(False,True),(False,False)):
            folder=self.root/f'{sidecar}-{stderr}';folder.mkdir()
            sink=io.StringIO()
            if not stderr:sink.close()
            real_link=writer.os.link
            def link(src,dst):
                if not sidecar and Path(dst).name=='report-errors.json':raise OSError('private path')
                return real_link(src,dst)
            def completed(args):
                write_report(folder,data)
                return data['exit_code'],folder
            with patch('workbench.cli.execute',side_effect=completed),patch.object(writer.os,'link',link), \
                 patch('workbench.observed_html.render',side_effect=ValueError('private message')), \
                 contextlib.redirect_stderr(sink),contextlib.redirect_stdout(io.StringIO()):
                code=main(['run','--package','dev.reader'])
            self.assertEqual(code,json.loads((folder/'report.json').read_bytes())['exit_code'])
            self.assertNotIn('](observed-home.html)',(folder/'coverage.md').read_text())
            self.assertEqual((folder/'report-errors.json').exists(),sidecar)
            if sidecar:self.assertEqual(json.loads((folder/'report-errors.json').read_bytes()),
                                        [dict(phase='observed_html',type='ValueError')])
            if stderr:self.assertIn('diagnostic_write_failed OSError',sink.getvalue())
