import json
import unittest
import xml.etree.ElementTree as ET

from workbench.explore import explore, replay_fault


PKG = "demo.reader"


def tree(title, *actions, package=PKG, scroll=False):
    root = ET.Element("hierarchy")
    page = ET.SubElement(root, "node", {"package": package, "text": title, "scrollable": str(scroll).lower()})
    for label, attrs in actions:
        ET.SubElement(page, "node", {"package": package, "text": label, "clickable": "true", **attrs})
    return ET.tostring(root, encoding="unicode")


class Device:
    def __init__(self, pages, edges):
        self.pages, self.edges = pages, edges
        self.page = "home"
        self.calls = []

    def restart(self):
        self.calls.append("restart")
        self.page = "home"

    def source(self):
        return self.pages[self.page]

    def tap(self, selector):
        val, = selector.values()
        self.calls.append(val)
        self.page = self.edges[self.page, val]

    def scroll(self, direction):
        self.tap({"scroll": direction})


class ExploreTest(unittest.TestCase):
    def test_handles_cycles_siblings_and_nested_navigation(self):
        device = Device({
            "home": tree("首页", ("书架", {"resource-id": PKG + ":id/nav_library"}), ("分类", {})),
            "lib": tree("书架内容", ("详情", {})),
            "cat": tree("分类内容", ("详情", {})),
            "detail": tree("书籍信息", ("首页", {})),
        }, {
            ("home", PKG + ":id/nav_library"): "lib", ("home", "分类"): "cat",
            ("lib", "详情"): "detail", ("cat", "详情"): "detail", ("detail", "首页"): "home",
        })
        result = explore(device, PKG)
        self.assertEqual(len(result["pages"]), 4)
        self.assertEqual(result["summary"]["actions"], 5)
        self.assertTrue(all(c["status"] == "explored" for c in result["coverage"]))
        detail = next(p for p in result["pages"] if p["title"] == "书籍信息")
        self.assertEqual(detail["path"], [{"tap": {"id": PKG + ":id/nav_library"}}, {"tap": {"text": "详情"}}])
        self.assertEqual(result["issues"], [])
        json.dumps(result)

    def test_no_actions_on_unknown_duplicate_risky_checkable_or_hidden_controls(self):
        device = Device({"home": tree("起点",
            ("设置", {"resource-id": PKG + ":id/payOrder"}),
            ("搜索", {}), ("搜索", {}),
            ("Help", {"class": "android.widget.Switch"}),
            ("Danger", {}), ("书架", {"displayed": "false"}),
            ("购买", {"resource-id": PKG + ":id/shop"}),
            ("登录", {}), ("设置", {"enabled": "false"}))}, {})
        result = explore(device, PKG)
        self.assertEqual(device.calls, ["restart"])
        self.assertEqual(len(result["coverage"]), 8)
        self.assertTrue(all(c["status"] == "blocked" for c in result["coverage"]))
        self.assertEqual(result["issues"], [])

    def test_permission_dialog_and_external_page_are_blockers(self):
        for other in ["com.android.permissioncontroller", "some.other.app"]:
            with self.subTest(package=other):
                device = Device({"home": tree("Home", ("Details", {})),
                                 "external": tree("Sign in", ("Allow", {}), package=other)},
                                {("home", "Details"): "external"})
                result = explore(device, PKG)
                self.assertEqual(device.calls, ["restart", "Details"])
                self.assertEqual(result["coverage"][0]["status"], "blocked")
                self.assertEqual(result["issues"], [])

    def test_issue_at_platform_dialog_keeps_path_and_avoids_external_screenshots(self):
        device = Device({"home": tree("Home", ("Details", {})),
                         "dialog": tree("Not responding", ("Wait", {"resource-id": "android:id/aerr_wait"}),
                                        package="android")}, {("home", "Details"): "dialog"})
        def capture(name, xml):
            self.fail("Capture of OS or foreign windows is outside the target app")
        result = explore(device, PKG, evidence=capture)
        issue, = result["issues"]
        self.assertEqual(issue["kind"], "ANR")
        self.assertEqual(issue["steps"], [{"tap": {"text": "Details"}}])
        self.assertEqual(issue["evidence"], [])
        self.assertEqual(issue["signal"], "system_dialog")
        self.assertEqual(result["coverage"][0]["status"], "failed")

    def test_render_failure_is_not_an_app_crash(self):
        device = Device({"home": tree("Home", ("Details", {})), "bad": "<bad"}, {("home", "Details"): "bad"})
        result = explore(device, PKG)
        self.assertEqual(result["coverage"][0]["status"], "blocked")
        self.assertFalse(result["issues"])

    def test_page_action_depth_limits_and_no_change_are_not_passed(self):
        dev = Device({"home": tree("Home", ("Details", {}), ("About", {}), scroll=True),
                      "detail": tree("Page", ("Home", {}))},
                     {("home", "Details"): "detail", ("home", "About"): "home", ("home", "down"): "home"})
        for kwargs, max_actions in [({"max_depth": 0}, 0), ({"max_actions": 1}, 1), ({"max_pages": 1}, 3)]:
            with self.subTest(kwargs=kwargs):
                result = explore(dev, PKG, **kwargs)
                self.assertEqual(result["summary"]["actions"], max_actions)
                self.assertIn("skipped", {c["status"] for c in result["coverage"]})
                if kwargs == {"max_pages": 1}:
                    self.assertEqual(len(result["pages"]), 1)
                    self.assertEqual(result["coverage"][-1]["status"], "same_page")

    def test_changed_root_blocks_replay(self):
        class Changing(Device):
            def restart(self):
                super().restart()
                if self.calls.count("restart") > 1:
                    self.page = "login"
        device = Changing({"home": tree("菜单", ("设置", {}), ("详情", {})),
                           "settings": tree("空设置"), "login": tree("登录", ("确认", {}))},
                          {("home", "设置"): "settings"})
        result = explore(device, PKG)
        self.assertNotIn("详情", device.calls)
        self.assertNotIn("确认", device.calls)
        self.assertTrue(any("恢复" in c["reason"] for c in result["coverage"]))

    def test_invalid_limits(self):
        for limits in [{"max_depth": -1}, {"max_actions": False}, {"max_pages": 0}]:
            with self.subTest(limits=limits), self.assertRaises(ValueError):
                explore(None, PKG, **limits)

    def test_replay_only_same_fault_at_same_step(self):
        def dialog(label):
            return tree("System",
                        (label, {"resource-id": "android:id/alertTitle"}),
                        ("Close", {"resource-id": "android:id/aerr_close"}), package="android")
        device = Device({"home": tree("Hub", ("Help", {})),
                         "detail": dialog("demo.reader keeps stopping")}, {("home", "Help"): "detail"})
        issue, = explore(device, PKG)["issues"]
        self.assertIn("含目标包名", issue["attribution"])
        repeat = replay_fault(device, PKG, issue, repeats=2, evidence=lambda name, xml: [name + ".xml"])
        self.assertEqual(repeat["coverage"][0]["status"], "reproduced")
        self.assertEqual(repeat["issues"][0]["failures"], 2)
        self.assertEqual(repeat["issues"][0]["evidence"], [])
        device.pages["detail"] = dialog("Other process keeps stopping")
        self.assertEqual(replay_fault(device, PKG, issue)["coverage"][0]["status"], "blocked")
        device.pages["detail"] = tree("Documentation")
        repeat = replay_fault(device, PKG, issue)
        self.assertEqual(repeat["coverage"][0]["status"], "not_observed")
        self.assertFalse(repeat["issues"])
        device.pages["home"] = dialog("demo.reader keeps stopping")
        self.assertEqual(replay_fault(device, PKG, issue)["coverage"][0]["status"], "blocked")

    def test_replay_revalidates_live_semantics_and_app(self):
        device = Device({"home": tree("Landing", ("Details", {"resource-id": "nav"})),
                         "fault": tree("Error", ("Close", {"resource-id": "android:id/aerr_close"}),
                                       package="android")}, {("home", "nav"): "fault"})
        issue, = explore(device, PKG)["issues"]
        self.assertIn("待核实", issue["attribution"])
        device.pages["home"] = tree("Changed", ("Delete", {"resource-id": "nav"}))
        device.calls.clear()
        repeat = replay_fault(device, PKG, issue)
        self.assertEqual(repeat["coverage"][0]["status"], "blocked")
        self.assertEqual(device.calls, ["restart"])
        with self.assertRaises(ValueError):
            replay_fault(device, "different.app", issue)

    def test_structure_discovers_unfamiliar_titles_but_skips_side_effects(self):
        root = ET.Element("hierarchy")
        def node(parent, **attrs):
            return ET.SubElement(parent, "node", {"package": PKG, **attrs})
        tabs = node(root, **{"class": "com.google.android.material.tabs.TabLayout"})
        node(tabs, text="Nouveautés", clickable="true")
        node(tabs, text="Acheter", clickable="true")
        listing = node(root, **{"class": "androidx.recyclerview.widget.RecyclerView"})
        first = node(listing, clickable="true")
        node(first, text="春天的火车", **{"resource-id": PKG + ":id/book_title"})
        second = node(listing, clickable="true")
        node(second, text="昨日的飞鸟", **{"resource-id": PKG + ":id/book_title"})
        row = node(root, clickable="true")
        node(row, text="活字展")
        node(row, **{"resource-id": PKG + ":id/ic_chevron_right"})
        risky = node(root, clickable="true")
        node(risky, text="Orbit")
        node(risky, **{"resource-id": PKG + ":id/send_email"})
        node(risky, **{"resource-id": PKG + ":id/ic_chevron_right"})
        node(root, text="未知动作", clickable="true")
        xml = ET.tostring(root, encoding="unicode")
        allowed = ["Nouveautés", "春天的火车", "昨日的飞鸟", "活字展"]
        device = Device({"home": xml}, {("home", s): "home" for s in allowed})
        result = explore(device, PKG)
        self.assertEqual(device.calls[1:], allowed)
        self.assertEqual([c["label"] for c in result["coverage"] if c["status"] == "blocked"],
                         ["Acheter", "Orbit", "未知动作"])

    def test_suggested_checks_use_destination_specific_safe_labels(self):
        from workbench.rules import validate_rules
        home = tree("Reader home", ("Details", {}), ("Library", {}))
        detail = tree("Book details", ("Library", {}))
        shelf = tree("Empty shelf", ("Home", {}))
        device = Device({"home": home, "book": detail, "shelf": shelf},
                        {("home", "Details"): "book", ("home", "Library"): "shelf",
                         ("book", "Library"): "shelf", ("shelf", "Home"): "home"})
        result = explore(device, PKG)
        rules = validate_rules(result["suggested_rules"])
        self.assertEqual([r["steps"][-1] for r in rules],
                         [{"expect": {"text": "Book details"}}, {"expect": {"text": "Empty shelf"}}])
        self.assertEqual([r["steps"][0] for r in rules],
                         [{"tap": {"text": "Details"}}, {"tap": {"text": "Library"}}])
        self.assertTrue(all(c["status"] == "explored" for c in result["coverage"]))
        device.pages["shelf"] = detail
        duplicate = explore(device, PKG)
        self.assertEqual(len(duplicate["suggested_rules"]), 1)

    def test_suggestion_ignores_private_dynamic_and_uninformative_content(self):
        root = ET.Element("hierarchy")
        for value, attrs in [("Supplied name", {"class": "android.widget.EditText"}),
                             ("About", {"password": "true"}),
                             ("Library", {"resource-id": PKG + ":id/user_name"}),
                             ("12:25", {"resource-id": PKG + ":id/page_title"}),
                             ("987654", {"resource-id": PKG + ":id/screen_title"}),
                             ("Someone", {"class": "android.widget.TextView"}),
                             ("Home", {})]:
            ET.SubElement(root, "node", {"package": PKG, "text": value, **attrs})
        device = Device({"home": tree("Home", ("Details", {})), "private": ET.tostring(root, encoding="unicode")},
                        {("home", "Details"): "private"})
        self.assertEqual(explore(device, PKG)["suggested_rules"], [])

    def test_leaf_action_labels_require_single_semantics_and_unique_label(self):
        root = ET.Element("hierarchy")
        def leaf(text="", desc="", attrs=None):
            return ET.SubElement(root, "node", {"package": PKG, "text": text, "content-desc": desc,
                                                "clickable": "true", **(attrs or {})})
        leaf("Save to library", attrs={"resource-id": "add_book"})
        leaf("Favorite", "Favorite", attrs={"resource-id": "star"})
        leaf("Bookmark", attrs={"resource-id": "buy_book"})
        leaf("Attach", "Buy")
        leaf("Mark", attrs={"resource-id": "one"})
        leaf("Mark", attrs={"resource-id": "two"})
        parent = leaf("Add to library", attrs={"resource-id": "save"})
        ET.SubElement(parent, "node", {"package": PKG, "text": "Buy"})
        leaf(desc="收藏", attrs={"resource-id": "star_book"})
        result = explore(Device({"home": ET.tostring(root, encoding="unicode")}, {}), PKG)
        labels = {r["leaf_action_label"]: r["leaf_action_selector"] for r in result["coverage"]
                  if "leaf_action_label" in r}
        self.assertEqual(labels, {"Favorite": {"text": "Favorite"}, "收藏": {"desc": "收藏"}})

    def test_process_exit_after_failed_tap_detects_desktop_crash_and_retests(self):
        class Crash(Device):
            crash = True
            history = []
            def exit_events(self):
                return self.history
            def tap(self, selector):
                super().tap(selector)
                if self.crash:
                    self.history.insert(0, {"key": len(self.history) + 1, "kind": "process_crash",
                                            "detail": "2026-01-01 process crashed"})
                    raise RuntimeError("Connection lost")
        dev = Crash({"home": tree("Landing", ("Details", {})), "next": tree("Information")},
                    {("home", "Details"): "next"})
        dev.history = [{"key": "older", "kind": "process_anr", "detail": "OLD"}]
        no_capture = lambda *args: self.fail("Screenshot after lost connection")
        issue, = explore(dev, PKG, evidence=no_capture)["issues"]
        self.assertEqual(issue["kind"], "app_error")
        self.assertEqual(issue["signal"], "exit_history")
        self.assertIn("2026-01-01", issue["actual"])
        self.assertEqual(len(issue["steps"]), 1)
        self.assertEqual(replay_fault(dev, PKG, issue)["coverage"][0]["status"], "reproduced")
        dev.crash = False
        self.assertEqual(replay_fault(dev, PKG, issue)["coverage"][0]["status"], "not_observed")
        self.assertEqual(explore(dev, PKG)["issues"], [])

    def test_spawn_anr_finds_one_issue_and_excludes_launcher_xml(self):
        class Anr(Device):
            def restart(self):
                super().restart()
                self.page = "desktop"
                self.count += 1
            def exit_events(self):
                return [{"key": str(i), "kind": "process_anr", "detail": f"ANR-{i}"}
                        for i in range(self.count, 0, -1)]
        dev = Anr({"desktop": tree("Phone launcher", package="launcher")}, {})
        dev.count = 0
        issue, = explore(dev, PKG, evidence=lambda *args: self.fail("Foreign window"))["issues"]
        self.assertEqual(issue["kind"], "ANR")
        self.assertEqual(issue["path"], [])
        self.assertIn("ANR-1", issue["actual"])
        self.assertEqual(issue["evidence"], [])
        result = replay_fault(dev, PKG, issue)
        self.assertEqual(result["coverage"][0]["status"], "reproduced")
        self.assertEqual(result["coverage"][0]["attempts"][0]["exit_detail"], "ANR-2")


if __name__ == "__main__":
    unittest.main()
