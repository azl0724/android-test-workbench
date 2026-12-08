"""Keep the production lookup/guard/click code; vary the W3C peer's timing."""
import unittest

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
                    if phase=="first_navigation":
                        p.arm=True
                explore(p,PKG,max_actions=2,page_event=event)
                self.assertEqual(p.lookups,lookups)
                self.assertEqual(p.clicks,clicks)
                self.assertEqual("return" in phases,returned)
