"""Keep the production lookup/guard/click code; vary the W3C peer's timing."""
import unittest
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from test_explore import tree, PKG
from workbench.android import AndroidDevice, _ELEMENT
from workbench.explore import explore


class Peer(AndroidDevice):
    def __init__(self, timing):
        super().__init__(PKG)
        self._path = "/session/one"
        self.timing = timing
        self.clicks = []
        self.lookups = 0
        self.here = "Home"
        self.arm = False

    def restart(self):
        self.here = "Home"

    def exit_events(self):
        return []

    def _request(self, method, suffix, body=None):
        if suffix == "/source":
            if self.arm and self.timing == "before_lookup":
                self.here = "Home"
            return tree("Page "+self.here, ("Home", {}))
        if suffix == "/execute/sync":
            return PKG
        if suffix == "/elements":
            self.lookups += 1
            if self.lookups == 2 and self.timing == "in_lookup":
                self.here = "Home"
            return [{_ELEMENT:self.here}]
        if suffix.endswith("/attribute/text"):
            return "Changed" if self.arm and self.timing=="changed_control" else "Home"
        if suffix.endswith("/enabled"):
            return True
        if suffix == "/element/"+self.here+"/click":
            self.clicks.append(self.here)
            self.here = "Catalog" if self.here=="Home" and not self.arm else "Home"
            self._dirty = False
            return
        raise AssertionError((method,suffix))


class GuardTest(unittest.TestCase):
    def test_cli_reports_last_observation_on_blocked_home_lookup(self):
        from workbench.cli import main, execute
        from workbench.explore import _screen
        from workbench.report import _literal

        class DriftPeer(Peer):
            def __enter__(self): return self
            def __exit__(self, *args): pass

            def _request(self, method, suffix, body=None):
                if suffix == "/elements" and self.lookups == 1:
                    self.here = self.timing
                return super()._request(method, suffix, body)

        for destination in ("Home", "Other"):
            with self.subTest(destination=destination), tempfile.TemporaryDirectory() as tmp:
                peer = DriftPeer(destination)
                with patch("workbench.cli.execute", side_effect=lambda args:
                           execute(args, lambda *a, **kw: peer)):
                    rc = main(["run", "--package", PKG, "--output", tmp,
                               "--page-evidence", "--max-actions", "2"])
                folder, = Path(tmp).iterdir()
                data = json.loads((folder / "report.json").read_text(encoding="utf-8"))
                md = (folder / "coverage.md").read_text(encoding="utf-8")
                self.assertEqual(rc, data["exit_code"])
                blocked, = [r for r in data["exploration"]["coverage"]
                            if "navigation_source_or_entry_changed" in r["reason"]]
                key = _screen(tree("Page "+destination, ("Home", {})), PKG).key
                self.assertEqual(blocked["last_observed_page"], key)
                self.assertIn(_literal(blocked["reason"])+"\n  - 最近观测　"+_literal(key), md)
                self.assertIn("没有“点击获确认后再次观察到首页”的页面记录", md)
                self.assertNotIn("未记录再次观察到首页", md)
                self.assertEqual(peer.clicks, ["Home"])
                self.assertEqual([r["number"] for r in data["navigation_dispatches"]], [1, 2])
                self.assertEqual([r["phase"] for r in data["page_evidence"]],
                                 ["home", "different_page_observed"])

    def test_identical_wire_observations_do_not_prove_a_transition(self):
        class Twin(Peer):
            def _request(self, method, suffix, body=None):
                if suffix.endswith("/click") and self.here=="Catalog" and self.timing=="autonomous":
                    # The same stable handle now receives a click on the home page.
                    self.here="Home"
                    self.clicks.append(self.here)
                    result=None
                else:
                    result=super()._request(method,suffix,body)
                self.wire.append((method,suffix,body,result))
                return result
        runs=[]
        for timing in ("stable","autonomous"):
            p=Twin(timing); p.wire=[]; ops=[]; rows=[]
            def observe(phase,*v):
                rows.append((phase,v))
                if phase=="different_page_observed": p.arm=True
            result=explore(p,PKG,max_actions=2,page_event=observe,dispatches=ops)
            self.assertEqual(ops[-1]["receipt"],"acknowledged")
            self.assertEqual(ops[-1]["transition_cause"],"unproven")
            self.assertEqual(ops[-1]["subsequently_observed_page"],ops[0]["subsequently_observed_page"])
            self.assertEqual(rows[-1][0],"home_observed_again")
            self.assertEqual(p.clicks[-1],"Home" if timing=="autonomous" else "Catalog")
            runs.append((p.wire,ops,rows,result))
        self.assertEqual(runs[0],runs[1])

    def test_lost_reply_uses_a_number_preflight_block_does_not(self):
        class Lost(Peer):
            def _request(self,method,suffix,body=None):
                if suffix=="/source":
                    actions=[("Help",{}),("Catalog",{})] if self.here=="Home" else [("Home",{})]
                    return tree("Page "+self.here,*actions)
                if suffix=="/elements":
                    self.handle=next(s for s in ("Help","Home","Catalog") if "'"+s+"'" in body["value"])
                    return [{_ELEMENT:self.handle}]
                if suffix.endswith("/attribute/text"):return self.handle
                if suffix.endswith("/click"):
                    self.clicks.append(self.handle)
                    if self.handle=="Help":raise TimeoutError("reply lost")
                    self.here=self.handle
                    return
                return super()._request(method,suffix,body)
        p=Lost("stable"); ops=[]
        result=explore(p,PKG,max_actions=3,page_event=lambda *a:None,dispatches=ops)
        self.assertEqual(p.clicks,["Help","Catalog","Home"])
        self.assertEqual([x["number"] for x in ops],list(range(1,6)))
        self.assertEqual([x["step"] for x in ops],[{"restart":True},{"tap":{"text":"Help"}},
                         {"restart":True},{"tap":{"text":"Catalog"}},{"tap":{"text":"Home"}}])
        self.assertEqual([x["receipt"] for x in ops],["acknowledged","unknown"]+["acknowledged"]*3)
        self.assertIsNone(ops[1]["subsequently_observed_page"])
        self.assertEqual(result["summary"]["navigation_operations"],5)
        p=Peer("in_lookup"); ops=[]
        explore(p,PKG,max_actions=2,page_event=lambda phase,*a:setattr(p,"arm",True)
                if phase=="different_page_observed" else None,dispatches=ops)
        self.assertEqual([x["number"] for x in ops],[1,2])

    def test_actual_click_and_return_counts(self):
        for timing,lookups,clicks,returned in [
                ("before_lookup",1,["Home"],False),
                ("in_lookup",2,["Home"],False),
                ("changed_control",2,["Home"],False),
                ("stable",2,["Home","Catalog"],True)]:
            with self.subTest(timing=timing):
                p=Peer(timing)
                phases=[]
                def event(phase,*args):
                    phases.append(phase)
                    if phase=="different_page_observed":
                        p.arm=True
                explore(p,PKG,max_actions=2,page_event=event)
                self.assertEqual(p.lookups,lookups)
                self.assertEqual(p.clicks,clicks)
                self.assertEqual("home_observed_again" in phases,returned)
