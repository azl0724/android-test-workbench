"""Synthetic adapter, real CLI dispatch and report writer; no Android I/O."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_explore import PKG, tree
from test_page_evidence import Fixture, png
from workbench import cli
from workbench.business_html import render


def trial(root):
    class Host(Fixture):
        metadata = {"source": "synthetic host adapter, not Android"}
        copy_owned_window_png = None
        def __enter__(self): return self
        def __exit__(self, *args): closed.append(self)
        def screenshot(self): raise AssertionError("unexpected display capture")

    closed = []
    def device(package, *, serial, appium_port):
        assert (package, appium_port) == (PKG, 49177)
        return Host({"home":tree("Menu", ("Catalog", {})),
                     "detail":tree("Catalog", ("Home", {}))},
                    {("home","Catalog"):"detail", ("detail","Home"):"home"})

    rules = root / "rules.json"
    rules.write_text(json.dumps({"rules":[{"id":"synthetic.missing", "name":"Synthetic missing title",
        "timeout":0, "steps":[{"expect":{"text":"Missing title"}}]}]}), encoding="utf-8")
    flags = ["--rules",str(rules),"--html-report","--page-evidence","--appium-port","49177"]
    reports = []
    execute = cli.execute
    with patch.object(cli, "execute", side_effect=lambda args: execute(args, device)):
        for mode in ("run", "retest"):
            dest = root / mode
            if mode == "run":
                extra = ["--package",PKG,"--max-actions","2"]
            else:
                path, data, _ = reports[0]
                extra = ["--report",str(path),"--issue",data["issues"][0]["id"]]
            rc = cli.main([mode,*extra,*flags,"--output",str(dest)])
            if rc != 1: raise AssertionError((mode,rc))
            path, = dest.glob("*/report.json")
            reports.append((path,json.loads(path.read_text()),path.with_suffix(".html").read_text()))
    return closed,reports


class IntegratedTrial(unittest.TestCase):
    def test_image_requires_matching_live_frame_not_path_or_other_session(self):
        from workbench.business_html import page_observations
        import hashlib
        raw = png()
        digest = hashlib.sha256(raw).hexdigest()
        data = {"page_evidence":[dict(session_sha256="a"*64,navigation_operation=2,
                                      target="C",png_sha256=digest,png="external.png")]}
        for session, seq, target, expected in [("a",2,"C",True),("b",2,"C",False),
                                               ("a",1,"C",False),("a",2,"H",False)]:
            html = page_observations(data,{(session*64,seq,target,digest):raw})
            self.assertEqual("<img " in html,expected)
            self.assertNotIn("external.png",html)

    def test_run_then_retest_actual_issue(self):
        with tempfile.TemporaryDirectory() as tmp:
            closed, ((_,run,html),(_,retest,replayed)) = trial(Path(tmp))
        self.assertEqual(len(closed), 2)
        self.assertEqual(closed[0].calls[:3], ["restart","Catalog","Home"])
        self.assertEqual([r["navigation_operation"] for r in run["page_evidence"]],[1,2,3])
        self.assertIn("变化原因未证",html)
        self.assertIn("&lt;hierarchy",html)
        self.assertIn("window_pixel_source_unavailable",html)
        self.assertNotIn("<img ",html)
        self.assertEqual(retest["mode"],"retest")
        self.assertEqual(retest["baseline"]["issue"],run["issues"][0]["id"])
        self.assertIn("fault_window_unbound",replayed)
        self.assertIn("0/1",replayed)
        # A stale XML/path claim is not fetched into a portable report.
        for row in run["page_evidence"]:
            row.update(structure_xml="<script>stale</script>",xml="/not/read",png="/not/read")
        bad = render(run)
        self.assertNotIn("<script>",bad)
        self.assertNotIn("<img ",bad)
        self.assertIn("未附可核对的结构 XML",bad)
