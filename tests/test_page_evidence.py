import tempfile
import unittest
import struct
import zlib
import json
from pathlib import Path

from test_explore import Device, PKG, tree
from workbench.explore import explore
from workbench.page_evidence import PageEvidence
from workbench.page_png import valid_png


def chunk(tag, value):
    return struct.pack(">I",len(value))+tag+value+struct.pack(">I",zlib.crc32(tag+value))


def png(raw=b"\0\x91\x82\x73", compressed=None):
    return (b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",1,1,8,2,0,0,0))
            +chunk(b"IDAT",zlib.compress(raw) if compressed is None else compressed)+chunk(b"IEND",b""))


class Fixture(Device):
    def tap_observed(self, selector, validate, session, dispatch):
        validate(self.source())
        dispatch(lambda:self.tap(selector))

    def session_fingerprint(self):
        return "a"*64

    def foreground(self):
        return PKG

    def copy_owned_window_png(self,package,session):
        assert package==PKG and session==self.session_fingerprint()
        return png()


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
        for budget,phases in [(0,["home"]),(1,["home","different_page_observed"]),
                              (2,["home","different_page_observed","home_observed_again"])]:
            d=self.fixture()
            root,rows,result=self.execute(d,budget)
            control=self.fixture()
            baseline=explore(control,PKG,max_actions=budget)
            for row,old in zip(result["coverage"],baseline["coverage"],strict=True):
                if row["status"]=="explored":
                    self.assertIn("原因未证",row["reason"])
                    old["reason"]=row["reason"]
            self.assertEqual(result,baseline)
            self.assertEqual(d.calls,control.calls)
            self.assertEqual([r["phase"] for r in rows],phases)
            self.assertEqual([r["navigation_operation"] for r in rows],list(range(1,len(rows)+1)))
            self.assertTrue(all((root/r["png"]).is_file() for r in rows))
            if budget==2:
                self.assertEqual(rows[0]["target"],rows[2]["target"])
                self.assertEqual(rows[2]["step"],{"tap":{"text":"Home"}})

    def test_failed_capture_retains_observed_xml(self):
        d=self.fixture()
        def fail(*args):
            raise OSError("private error message")
        d.copy_owned_window_png=fail
        root,rows,_=self.execute(d,1)
        for r in rows:
            self.assertEqual(r["reason"],"owned_window_capture")
            self.assertTrue((root/r["xml"]).is_file())
            self.assertNotIn("png",r)
            self.assertNotIn("private error",str(r))

    def test_drift_after_capture_discards_png(self):
        d=self.fixture()
        def drift(*args):
            d.foreground=lambda:"external.app"
            return png()
        d.copy_owned_window_png=drift
        root,rows,_=self.execute(d,0)
        self.assertEqual(rows[0]["reason"],"window_after_png")
        self.assertFalse(list(root.rglob("*.png")))

    def test_composited_screenshot_never_requested_even_for_clean_xml(self):
        d=self.fixture()
        d.copy_owned_window_png=None
        d.page_png=d.screenshot=lambda: self.fail("composited screenshot requested")
        root,rows,_=self.execute(d,2)
        self.assertEqual(len(rows),3)
        self.assertTrue(all(r["reason"]=="window_pixel_source_unavailable" and (root/r["xml"]).is_file() for r in rows))
        self.assertFalse(list(root.rglob("*.png")))

    def test_drift_to_home_before_home_click_is_not_return(self):
        class Drift(Fixture):
            def __init__(self):
                super().__init__({"home":tree("Menu",("Catalog",{})),
                                  "detail":tree("Details",("Catalog",{}))},
                                 {("home","Catalog"):"detail"})
                self.pending=False
            def copy_owned_window_png(self,package,session):
                if self.page=="detail":
                    self.pending=True
                return png()
            def source(self):
                current=super().source()
                if self.pending:
                    self.pending=False
                    self.page="home"
                    self.edges["home","Catalog"]="home"
                return current
        d=Drift()
        _,rows,result=self.execute(d,4)
        self.assertEqual(d.calls,["restart","Catalog"])
        self.assertTrue(any("navigation_source_or_entry_changed" in r["reason"] for r in result["coverage"]))
        self.assertEqual([r["phase"] for r in rows],["home","different_page_observed"])

    def test_incomplete_png_never_committed(self):
        ok=png()
        self.assertIs(valid_png(ok),ok)
        for bad in [ok[:8],ok[:-1],ok+b"!",png(b"\5abc"),png(b"\0a"),
                    png(compressed=zlib.compress(b"\0abc")[:-2]),ok[:-5]+b"z"+ok[-4:]]:
            d=self.fixture()
            d.copy_owned_window_png=lambda *unused:bad
            root,rows,_=self.execute(d,0)
            self.assertEqual(rows[0]["reason"],"png_decode")
            self.assertTrue((root/rows[0]["xml"]).is_file())
            self.assertFalse(list(root.rglob("*.png")))

    def test_legacy_python_namespace_without_option(self):
        from workbench.cli import execute,parser
        d=self.fixture()
        class OldDevice(Fixture):
            metadata={}
            def __enter__(self): return self
            def __exit__(self,*exc): pass
        with tempfile.TemporaryDirectory() as folder:
            args=parser().parse_args(["run","--package",PKG,"--output",folder])
            del args.page_evidence
            rc,root=execute(args,lambda *a,**kw:OldDevice(d.pages,d.edges))
            self.assertEqual(rc,0)
            self.assertNotIn("page_evidence",json.loads((root/"report.json").read_text()))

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
