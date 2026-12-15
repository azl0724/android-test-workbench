"""Synthetic XML only. These tests provide no phone evidence."""
from hashlib import sha256
import json
import unittest

from workbench.blind.screen import interpret
from workbench.clone.explorer import explore, inspect


PKG = "org.example.app"


def button(label, extra=""):
    return (f'<node package="{PKG}" text="{label}" class="Button" '
            f'clickable="true" enabled="true" {extra}/>')


def frame(title, body=""):
    return f'<hierarchy><node package="{PKG}" class="TextView" text="{title}"/>{body}</hierarchy>'


def page(title, *labels):
    return inspect(frame(title, "".join(map(button, labels))), PKG, PKG)


class ExplorerTests(unittest.TestCase):
    def test_legacy_and_new_identity(self):
        xml = frame("起点", button("帮助"))
        raw = interpret(xml, PKG, PKG)
        item, = inspect(xml, PKG, PKG)["entries"]
        self.assertEqual((item["from"], item["key"]), (raw.state, raw.choices[0]["key"]))
        data = f'{raw.state}|{item["key"]}|tap'.encode()
        self.assertEqual(item["id"], "N" + sha256(data).hexdigest()[:16])

    def test_clock_countdown_and_selection(self):
        a = page("12:32 倒计时 32 秒", "菜单")
        b = page("12:33 倒计时 30 秒", "菜单")
        self.assertEqual(a["state"], b["state"])
        self.assertEqual(a["entries"][0]["id"], b["entries"][0]["id"])
        selected = frame("12:33 倒计时 30 秒", button("菜单", 'selected="true"'))
        c = inspect(selected, PKG, PKG)
        self.assertEqual(b["page"], c["page"])
        self.assertNotEqual(b["state"], c["state"])
        self.assertNotEqual(page("版本1")["state"], page("版本2")["state"])

    def test_hidden_ambiguous_writes_and_nested_risks(self):
        body = (button("返回") + button("帮助") * 2 + button("首页", 'displayed="false"')
                + button("菜单", 'checkable="true"') + button("关于", 'long-clickable="true"')
                + f'<node package="{PKG}" resource-id="x:id/clone_item">{button("设置")}</node>'
                + button("删除") + button("发送") + button("添加克隆") + button("未知"))
        start = inspect(frame("起点", body), PKG, PKG)
        trace = explore(start, lambda _: self.fail())
        self.assertEqual(trace["actions"], 0)
        self.assertEqual(len(trace["entries"]), 8)
        self.assertTrue(all(r["reason"] for r in trace["entries"]))

    def test_foreign_login_bad_xml(self):
        for xml, front in [(frame("菜单"), "foreign"), ("<bad>", PKG),
                           (frame("请输入验证码", button("帮助")), PKG),
                           (frame("菜单", '<node package="foreign"/>'), PKG)]:
            view = inspect(xml, PKG, front)
            self.assertTrue(view["barrier"])
            self.assertFalse(view["entries"])

    def test_depth_and_back(self):
        start = page("起点", "菜单", "关于")
        menu = page("次页", "帮助")
        end = page("末页", "详情")
        responses = iter([menu, end, menu, start, start])
        trace = explore(start, lambda _: next(responses), max_depth=2)
        json.dumps(trace)
        self.assertEqual([e["entry"]["kind"] for e in trace["events"]],
                         ["tap", "tap", "back", "back", "tap"])
        self.assertEqual(trace["depth"], 2)
        self.assertIn("深度", trace["entries"][-1]["reason"])
        self.assertIn("未观察", trace["entries"][1]["reason"])

    def test_budget_barrier_and_lost_result(self):
        start = page("起点", "菜单", "关于")
        for move, limit, count in [(lambda _: 1/0, 3, 1), (lambda _: start, 0, 0),
                                   (lambda _: inspect("<bad>", PKG, PKG), 3, 1)]:
            trace = explore(start, move, max_actions=limit)
            self.assertEqual(trace["actions"], count)
            self.assertTrue(all(r["reason"] for r in trace["entries"]))
        for cap in (-1, 241, True):
            with self.assertRaises(ValueError):
                explore(start, None, max_actions=cap)

    def test_back_mismatch_records_new_entries_then_stops(self):
        replies = iter([page("次页"), page("意外页", "帮助")])
        trace = explore(page("起点", "菜单", "详情"), lambda _: next(replies))
        self.assertIn("未恢复", trace["end"])
        self.assertEqual(trace["actions"], 2)
        self.assertEqual(len(trace["entries"]), 3)

    def test_scroll_never_counts_as_entry(self):
        body = f'<node package="{PKG}" enabled="true" scrollable="true" class="ListView"/>'
        start = inspect(frame("列表", body), PKG, PKG)
        trace = explore(start, lambda _: page("末页", "删除"))
        self.assertEqual(trace["actions"], 1)
        self.assertEqual([r["label"] for r in trace["entries"]], ["删除"])
