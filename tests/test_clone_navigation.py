"""No driver or hardware. Exercise discovery and replay with synthetic XML."""
from copy import deepcopy
from hashlib import sha256
import json
import unittest
from unittest.mock import patch

from workbench.blind.screen import interpret
from workbench.clone.navigation import PKG, discover, replay
from workbench.clone.report import coverage


def button(text, attrs=""):
    return (f'<node package="{PKG}" class="Button" enabled="true" clickable="true" '
            f'text="{text}" {attrs}/>')


def xml(title, *labels):
    body = "".join(button(label) for label in labels)
    return f'<hierarchy><node package="{PKG}" text="{title}"/>{body}</hierarchy>'


def view(source):
    tree = interpret(source, PKG, PKG)
    tree.xml = source
    tree.front = PKG
    return tree


def proof(name):
    return dict(name=name, xml=sha256(name.encode()).hexdigest(), png="a" * 64)


class Scripted:
    package = PKG

    def __init__(self, alias, *frames):
        self.details = dict(session_alias=alias)
        self.frames = iter(frames)
        self.now = next(self.frames)
        self.calls = []
        self.frame = 0

    def capture(self):
        self.frame += 1
        return view(self.now), proof(f'{self.details["session_alias"]}-{self.frame}')

    def front(self):
        return PKG

    def operate(self, raw, tree):
        if raw == "back":
            self.calls.append("back")
        else:
            if raw not in tree.choices or raw["reason"]:
                raise ValueError("unsafe")
            self.calls.append(raw["label"])
        self.now = next(self.frames)


class NavigationTests(unittest.TestCase):
    def setUp(self):
        self.home = xml("private_title", "菜单", "添加克隆", "private_person", "登录", "支付", "发送")
        self.menu = xml("二级", "帮助")
        self.end = xml("三级")
        self.frames = self.home, self.menu, self.end, self.menu, self.home
        tree = view(self.home)
        self.base = [dict(id=f"F9{i:03d}", entry=entry, reason=entry["reason"],
                          **{"from": tree.state}) for i, entry in enumerate(tree.choices)]
        self.base.append(dict(self.base[0], id="F9999", **{"from": "other-state"}))

    def receipt(self, session):
        return dict(op="add", source=view(self.home).state, target=view(xml("选择测试夹具")).state,
                    entry=self.base[1]["entry"], before=proof(session + "-add-before"),
                    after=proof(session + "-add-after"))

    def test_exact_ids_business_merge_with_independent_replay(self):
        phone = Scripted("first", *self.frames)
        cases, plan = discover(phone, phone.capture, self.base, actions=[self.receipt("first")])
        self.assertEqual(phone.calls, ["菜单", "帮助", "back", "back"])
        prior = coverage(cases)
        self.assertEqual((prior["known"], prior["executed"], prior["verified"]), (8, 3, 0))
        self.assertEqual(prior["baseline_executed"], 2)
        self.assertNotIn("private_", json.dumps([plan, cases], ensure_ascii=False))
        for entry in cases:
            self.assertTrue(entry["reason"])
        original = deepcopy([cases, plan])
        phone = Scripted("second", *self.frames)
        with patch("workbench.clone.explorer.explore", side_effect=AssertionError):
            rows = replay(phone, phone.capture, cases, json.loads(json.dumps(plan)),
                          actions=[self.receipt("second")])
        self.assertEqual(original, [cases, plan])
        self.assertEqual(phone.calls, ["菜单", "帮助", "back", "back"])
        self.assertEqual(coverage(rows)["verified"], 3)
        self.assertEqual(coverage(rows)["baseline_verified"], 2)
        self.assertIsNone(next(r for r in rows if r["id"] == "F9999")["first"])
        self.assertEqual(rows[1]["replay"]["before"]["name"], "second-add-before")
        self.assertEqual(rows[1]["label"], "添加克隆")

    def test_mismatched_business_receipt_never_credits_new_or_changed_actions(self):
        phone = Scripted("a", *self.frames)
        cases, plan = discover(phone, phone.capture, self.base, [self.receipt("a")])
        for change, status in [({"op": "select"}, "blocked"), ({"source": "other"}, "blocked"),
                               ({"target": "unexpected"}, "failed")]:
            phone = Scripted("b", *self.frames)
            rows = replay(phone, phone.capture, cases, plan, [dict(self.receipt("b"), **change)])
            self.assertEqual(rows[1]["status"], status)
            self.assertEqual(len(rows), len(cases))

    def test_unchanged_is_executed_and_unverified(self):
        page = xml("初始", "菜单")
        phone = Scripted("first", page, page)
        cases, plan = discover(phone, phone.capture, [])
        self.assertEqual(coverage(cases)["executed"], 1)
        self.assertIn("未观察", cases[0]["reason"])
        self.assertFalse(cases[0]["runnable"])
        self.assertEqual(plan["events"], [])

    def test_wrong_destination_stops_and_preserves_frozen_expectation(self):
        phone = Scripted("first", *self.frames)
        cases, plan = discover(phone, phone.capture, self.base)
        phone = Scripted("second", self.home, xml("另一个页面", "帮助"))
        rows = replay(phone, phone.capture, cases, plan)
        self.assertEqual(rows[0]["expected"], cases[0]["expected"])
        self.assertEqual(rows[0]["status"], "failed")
        self.assertEqual(coverage(rows)["failed"], 1)
        self.assertEqual(phone.calls, ["菜单"])
        self.assertIsNone(rows[-1]["replay"])

    def test_changed_front_or_risk_stops_before_sending(self):
        phone = Scripted("first", *self.frames)
        cases, plan = discover(phone, phone.capture, self.base)
        with self.assertRaises(RuntimeError):
            replay(phone, phone.capture, cases, plan)
        for pkg, home in [("foreign", self.home),
                          (PKG, self.home.replace('text="菜单"', 'text="菜单" long-clickable="true"'))]:
            phone = Scripted("second", home)
            phone.front = lambda: pkg
            rows = replay(phone, phone.capture, cases, plan)
            self.assertEqual(phone.calls, [])
            self.assertEqual(rows[0]["status"], "blocked")

    def test_unknown_tap_result_never_retries_or_invents_proof(self):
        phone = Scripted("first", self.home)
        cases, plan = discover(phone, phone.capture, self.base)
        self.assertEqual(phone.calls, ["菜单"])
        self.assertIn("未知", cases[0]["reason"])
        self.assertEqual(coverage(cases)["executed"], 0)
        self.assertEqual(plan["events"], [])

    def test_changed_sealed_path_or_expectation_prevents_replay(self):
        phone = Scripted("first", *self.frames)
        cases, plan = discover(phone, phone.capture, self.base)
        mutated = deepcopy(plan)
        mutated["events"][0]["target"] = "rewritten"
        other = deepcopy(cases)
        other[0]["expected"] = "rewritten"
        phone = Scripted("second", *self.frames)
        for rows, program in [(cases, mutated), (other, plan)]:
            with self.assertRaises(RuntimeError):
                replay(phone, phone.capture, rows, program)
        self.assertEqual(phone.calls, [])

    def test_counter_normalization_does_not_duplicate_business_entry(self):
        page = xml("倒计时 19 秒", "添加克隆")
        phone = Scripted("first", page)
        action = dict(self.receipt("first"), entry=view(page).choices[0], source=view(page).state)
        rows, plan = discover(phone, phone.capture, [], [action])
        self.assertEqual(coverage(rows)["known"], 1)
        self.assertEqual(len(plan["business"]), 1)
        self.assertEqual(phone.calls, [])

    def normalized_receipt(self, session):
        token = "ATW" + session * 16
        source = view(xml("自建分身", token))
        target = view(xml("进程 " + session * 32))
        stable = view(xml("自建分身", "测试标记占位"))
        return dict(op="launch", source=source.state, entry=source.choices[0], target=target.state,
                    normalized=dict(source=stable.state, entry=stable.choices[0],
                                    target=view(xml("进程占位")).state),
                    before=proof(session + "-open-before"), after=proof(session + "-open-after"))

    def test_only_business_n_uses_stable_source_key_and_target(self):
        a, b = map(self.normalized_receipt, "ab")
        norm = a["normalized"]
        self.assertNotEqual(a["source"], b["source"])
        self.assertNotEqual(a["entry"]["key"], b["entry"]["key"])
        self.assertNotEqual(a["target"], b["target"])
        phone = Scripted("a", xml("自建分身", "ATW" + "a" * 16))
        cases, plan = discover(phone, phone.capture, [], [a])
        self.assertEqual(len(cases), 1)
        seed = f'{norm["source"]}|{norm["entry"]["key"]}|tap'
        self.assertEqual(cases[0]["id"], "N" + sha256(seed.encode()).hexdigest()[:16])
        phone = Scripted("b", self.end)
        rows = replay(phone, phone.capture, cases, plan, [b])
        self.assertEqual(rows[0]["status"], "verified")
        for change, status in [({"op": "restart"}, "blocked"), ({"normalized": None}, "blocked"),
                               ({"normalized": dict(norm, target="unexpected")}, "failed"),
                               ({"normalized": dict(norm, source="other")}, "blocked"),
                               ({"normalized": dict(norm, entry=b["entry"])}, "blocked")]:
            result = replay(phone, phone.capture, cases, plan, [dict(b, **change)])
            self.assertEqual(result[0]["status"], status)
        self.assertEqual(phone.calls, [])

    def test_f_requires_raw_source_and_control_even_with_matching_normalized_receipt(self):
        a, b = map(self.normalized_receipt, "ab")
        a.update(source=self.base[1]["from"], entry=self.base[1]["entry"])
        phone = Scripted("a", self.end)
        cases, plan = discover(phone, phone.capture, self.base, [a])
        self.assertEqual(plan["business"][0]["id"], self.base[1]["id"])
        self.assertEqual(plan["business"][0]["source"], a["source"])
        self.assertEqual(plan["business"][0]["key"], a["entry"]["key"])
        phone = Scripted("b", self.end)
        for change in ({"source": a["source"]}, {"entry": a["entry"]}):
            result = replay(phone, phone.capture, cases, plan, [dict(b, **change)])
            self.assertEqual(result[1]["status"], "blocked")
            self.assertIsNone(result[1]["replay"])
        b.update(source=a["source"], entry=a["entry"])
        result = replay(phone, phone.capture, cases, plan, [b])
        self.assertEqual(result[1]["status"], "verified")

    def test_normalized_identity_cannot_claim_f_or_manufacture_a_state_change(self):
        a = self.normalized_receipt("a")
        a["normalized"].update(source=self.base[1]["from"], entry=self.base[1]["entry"])
        phone = Scripted("a", self.end)
        cases, plan = discover(phone, phone.capture, self.base, [a])
        self.assertIsNone(cases[1]["first"])
        self.assertTrue(plan["business"][0]["id"].startswith("N"))
        a["normalized"]["target"] = a["normalized"]["source"]
        cases, plan = discover(phone, phone.capture, self.base, [a])
        self.assertEqual(plan["business"], [])
        self.assertFalse(cases[-1]["first"]["passed"])
