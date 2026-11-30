from copy import deepcopy
import unittest
from xml.etree import ElementTree as ET

from workbench.explore import explore
from workbench.probes import library_probe
from workbench.rules import run_rules, validate_rules

PKG = "dev.reader"


class Reader:
    def __init__(self, persist=False):
        self.persist = persist
        self.saved = False
        self.saves = 0
        self.restart()

    def restart(self):
        self.page = "Reader home"
        if not self.persist:
            self.saved = False

    def source(self):
        screens = {
            "Reader home": (["Reader home"], ["Details", "Library"]),
            "Book": (["Book", "Atlas"], ["Save to library", "Library"]),
            "My books": (["My books", "Atlas" if self.saved else "Empty shelf"], ["Home"]),
        }
        labels, buttons = screens[self.page]
        root = ET.Element("hierarchy")
        for value in labels + buttons:
            node = ET.SubElement(root, "node", package=PKG, text=value, displayed="true", enabled="true")
            node.set("class", "android.widget.Button" if value in buttons else "android.widget.TextView")
            if value in buttons:
                node.set("clickable", "true")
        return ET.tostring(root, encoding="unicode")

    def tap(self, selector):
        value = selector["text"]
        if value == "Save to library":
            self.saves += 1
            self.saved = True
        else:
            self.page = {"Details": "Book", "Library": "My books", "Home": "Reader home"}[value]


class AutoShelfTest(unittest.TestCase):
    def setUp(self):
        self.reader = Reader()
        self.graph = explore(self.reader, PKG)
        self.assertEqual(self.reader.saves, 0)
        self.save = next(r for r in self.graph["coverage"] if r["label"] == "Save to library")
        self.home = next(p for p in self.graph["pages"] if not p["path"])

    def test_discover_then_detect_lost_save_then_retest(self):
        original = deepcopy(self.graph)
        recipe, reason = library_probe(self.graph, "Atlas")
        self.assertEqual(reason, "")
        self.assertEqual(self.graph, original)
        self.assertEqual(recipe["id"], "auto.library-persistence")
        validate_rules([recipe])
        recipe["timeout"] = 0
        failing = run_rules(self.reader, PKG, [recipe], repeats=2)
        self.assertEqual(self.reader.saves, 2)
        issue, = failing["issues"]
        self.assertEqual((issue["failures"], issue["observed"]), (2, 2))
        self.assertEqual(failing["coverage"][0]["attempts"][0]["step"], len(recipe["steps"]))
        self.assertEqual(run_rules(Reader(True), PKG, [recipe])["coverage"][0]["status"], "passed")

    def test_wrong_title_never_mutates(self):
        recipe, _ = library_probe(self.graph, "Another Book")
        recipe["timeout"] = 0
        result = run_rules(self.reader, PKG, [recipe])
        self.assertEqual(result["coverage"][0]["status"], "blocked")
        self.assertEqual(self.reader.saves, 0)

    def test_rejects_ambiguous_or_non_atomic_save(self):
        for scenario in ("duplicate", "composite", "bad_selector", "ambiguous library", "mixed panes"):
            with self.subTest(scenario=scenario):
                graph = deepcopy(self.graph)
                save = next(r for r in graph["coverage"] if r["label"] == "Save to library")
                if scenario == "duplicate":
                    graph["coverage"].append(deepcopy(save))
                elif scenario == "composite":
                    save.pop("leaf_action_label", None)
                elif scenario == "bad_selector":
                    save["path"][-1] = {"tap": {"text": "Buy now"}}
                elif scenario == "ambiguous library":
                    graph["coverage"].append(deepcopy(next(r for r in graph["coverage"]
                                                           if r["label"] == "Library" and r["page"] == self.home["id"])))
                else:
                    home_shelf = next(r for r in graph["coverage"] if r["label"] == "Library")
                    home_shelf["target"] = self.home["id"]
                rule, reason = library_probe(graph, "Atlas")
                self.assertIsNone(rule)
                self.assertTrue(reason)

    def test_requires_distinct_shelf_marker_to_avoid_stale_detail(self):
        for page in self.graph["pages"]:
            if page["title"] == "My books":
                page["title"] = "Library"
        self.graph["suggested_rules"] = []
        self.assertIsNone(library_probe(self.graph, "Atlas")[0])

    def test_rebound_button_id_uses_exact_visible_label(self):
        self.save["path"][-1] = {"tap": {"id": "dev.reader:id/primary"}}
        self.save["leaf_action_selector"] = {"desc": "Save to library"}
        recipe, _ = library_probe(self.graph, "Atlas")
        self.assertIn({"tap": {"desc": "Save to library"}}, recipe["steps"])
        self.save.pop("leaf_action_selector")
        self.assertIsNone(library_probe(self.graph, "Atlas")[0])

    def test_rejects_invalid_inputs_and_navigation_vocabulary(self):
        for title in ("", "  ", "Home\nBook", "library", "  Atlas", "Title" * 40, None):
            with self.subTest(title=title):
                self.assertIsNone(library_probe(self.graph, title)[0])
        self.assertIsNone(library_probe({}, "Atlas")[0])
