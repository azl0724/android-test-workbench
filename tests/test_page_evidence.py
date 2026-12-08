import tempfile
import unittest
from pathlib import Path

from test_explore import Device, PKG, tree
from workbench.explore import explore
from workbench.page_evidence import PageEvidence


class Fixture(Device):
    def session_fingerprint(self):
        return "a"*64

    def foreground(self):
        return PKG

    def page_png(self):
        return b"test PNG bytes"


class PageTests(unittest.TestCase):
    def fixture(self):
        return Fixture({"home":tree("Menu",("Catalog",{})), "detail":tree("Catalog",("Home",{}))},
                       {("home","Catalog"):"detail",("detail","Home"):"home"})

    def execute(self, d, n):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        sink=PageEvidence(root,d,PKG)
        result=explore(d,PKG,max_actions=n,page_event=sink)
        return root,sink.rows,result

    def test_real_edges_not_inferred_or_added(self):
        for budget,phases in [(0,["home"]),(1,["home","first_navigation"]),
                              (2,["home","first_navigation","return"])]:
            d=self.fixture()
            root,rows,result=self.execute(d,budget)
            control=self.fixture()
            self.assertEqual(result,explore(control,PKG,max_actions=budget))
            self.assertEqual(d.calls,control.calls)
            self.assertEqual([r["phase"] for r in rows],phases)
            self.assertEqual([r["navigation_operation"] for r in rows],list(range(1,len(rows)+1)))
            self.assertTrue(all((root/r["png"]).is_file() for r in rows))
            if budget==2:
                self.assertEqual(rows[0]["target"],rows[2]["target"])
                self.assertEqual(rows[2]["step"],{"tap":{"text":"Home"}})

    def test_failed_capture_retains_observed_xml(self):
        d=self.fixture()
        def fail():
            raise OSError("private error message")
        d.page_png=fail
        root,rows,_=self.execute(d,1)
        for r in rows:
            self.assertEqual(r["reason"],"app_element_screenshot")
            self.assertTrue((root/r["xml"]).is_file())
            self.assertNotIn("png",r)
            self.assertNotIn("private error",str(r))

    def test_drift_after_capture_discards_png(self):
        d=self.fixture()
        def drift():
            d.foreground=lambda:"external.app"
            return b"unowned"
        d.page_png=drift
        root,rows,_=self.execute(d,0)
        self.assertEqual(rows[0]["reason"],"window_after_png")
        self.assertFalse(list(root.rglob("*.png")))

    def test_changed_session_and_sensitive_fields(self):
        d=self.fixture()
        d.session_fingerprint=lambda:("a" if d.page=="home" else "b")*64
        _,rows,_=self.execute(d,1)
        self.assertEqual(rows[1]["reason"],"session_identity")
        d=self.fixture()
        d.pages["home"]=tree("secret",("Catalog",{"password":"true"}))
        root,rows,_=self.execute(d,1)
        self.assertEqual(rows[0]["reason"],"observed_window")
        self.assertFalse(list(root.rglob("*.xml")))
