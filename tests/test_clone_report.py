"""Offline report fixtures. No Appium actions or original device artifacts."""
from copy import deepcopy
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from workbench.clone import report


class Links(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.ids = []
        self.hrefs = []
        self.feed(path.read_text("utf-8"))

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.hrefs.append(dict(attrs)["href"])
        if tag == "article":
            self.ids.append(dict(attrs)["id"])


class CloneReport(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.rows = [self.row("F0002"), self.row("F0007"), self.row("N" + "b" * 16), self.row("L11")]
        self.rows[1].update(first=None, replay=None, reason="用途不明", status="blocked", runnable=False)
        self.rows[2].update(status="failed", reason="复测不符")
        self.rows[2]["replay"].update(passed=False, actual="缺少预期状态")

    def row(self, key):
        def frame(name):
            result = {"name": name}
            for ext in ("xml", "png"):
                data = f"mock-{name}.{ext}".encode()
                (self.folder / f"{name}.{ext}").write_bytes(data)
                result[ext] = sha256(data).hexdigest()
            return result

        def obs(session):
            return dict(session=session, before=frame(session + key + "-a"), after=frame(session + key + "-b"),
                        actual="状态可见", passed=True)

        return dict(id=key, module="测试", label="=1+1 <script> &", steps=["回到首页", "查看帮助"],
                    precondition="测试夹具", expected="看到状态", reason="", status="verified",
                    runnable=True, first=obs("one"), replay=obs("two"))

    def export(self):
        return report.export(self.folder, "本地离线夹具", self.rows)

    def test_roundtrip(self):
        payload = self.export()
        self.assertEqual(report.verify_exports(self.folder), payload)
        self.assertEqual(payload["coverage"],
                         dict(known=3, executed=2, verified=1, failed=1, blocked=1,
                              baseline_known=2, baseline_executed=1, baseline_verified=1))
        cases = json.loads((self.folder / "cases.json").read_bytes())["cases"]
        self.assertEqual(cases, self.rows)
        ids = [c["id"] for c in cases]
        with ZipFile(self.folder / "features.xlsx") as z:
            for path in z.namelist():
                ET.fromstring(z.read(path))
            sheet = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
        self.assertFalse(sheet.findall(".//{*}f"))
        rows = [[t.text or "" for t in row.findall(".//{*}t")] for row in sheet.findall(".//{*}row")]
        self.assertEqual(rows[0], report.HEADER)
        self.assertEqual([r[0] for r in rows[1:]], ids)
        self.assertEqual(rows[1][2], cases[0]["label"])
        self.assertEqual([h.get("location") for h in sheet.findall(".//{*}hyperlink")], ids)
        self.assertEqual(rows[3][-3:], ["明确失败", "未通过", "复测不符"])
        html = self.folder / "report.html"
        links = Links(html)
        self.assertCountEqual(links.ids, ids)
        self.assertNotIn("<script>", html.read_text("utf-8"))
        self.assertIn("两轮断言结论不同", html.read_text("utf-8"))
        for index, c in enumerate(cases, 1):
            for phase in ("first", "replay"):
                if c[phase]:
                    for point in ("before", "after"):
                        for ext in ("xml", "png"):
                            path = c[phase][point]["name"] + "." + ext
                            self.assertIn(path, links.hrefs)
                            self.assertIn(path, rows[index][7])

    def test_no_baseline_no_imaginary_results(self):
        payload = report.export(self.folder, "未连接原机", [])
        self.assertFalse(any(payload["coverage"].values()))
        self.assertIn("缺少原始映射", (self.folder / "report.html").read_text("utf-8"))
        self.assertEqual(Links(self.folder / "report.html").ids, [])

    def test_all_unverified_have_individual_reasons(self):
        # Synthetic F9xxx IDs, never a reconstruction of the private inventory.
        ids = report.BASE["verified"] + [f"F{9000+n}" for n in range(26)]
        rows = [dict(self.rows[1], id=k, reason=f"阻断-{k}") for k in ids]
        payload = report.export(self.folder, "离线演示", rows)
        html = (self.folder / "report.html").read_text("utf-8")
        self.assertIn("已收录 26/26", html)
        self.assertEqual(payload["coverage"]["baseline_executed"], 0)
        self.assertEqual(payload["coverage"]["blocked"], 32)
        for key in ids:
            self.assertIn(f"阻断-{key}", html)

    def test_incomplete_replay_is_blocked_despite_first_pass(self):
        self.rows[0].update(status="blocked", replay=None, reason="无法复测")
        self.rows[1].update(first=self.row("F0007")["first"])
        self.rows[1]["first"]["passed"] = False
        stats = self.export()["coverage"]
        self.assertEqual((stats["verified"], stats["blocked"], stats["executed"]), (0, 2, 3))

    def test_export_cannot_mix_independent_tasks_or_contradict_two_passes(self):
        original = self.export()
        for reason in ("mixed_first", "mixed_replay", "same_session", "cross_session_frame",
                       "digest_conflict", "blocked_double_pass"):
            rows = deepcopy(self.rows)
            if reason == "mixed_first":
                rows[2]["first"]["session"] = "other"
            elif reason == "mixed_replay":
                rows[3]["replay"]["session"] = "other"
            elif reason == "same_session":
                for row in rows:
                    if row["replay"]:
                        row["replay"]["session"] = " one "
            elif reason == "cross_session_frame":
                rows[3]["replay"]["before"] = rows[0]["first"]["after"]
            elif reason == "digest_conflict":
                rows[3]["first"]["before"]["name"] = rows[0]["first"]["after"]["name"]
            else:
                rows[0].update(status="blocked", reason="等待复测")
            with self.subTest(reason=reason):
                with self.assertRaises(ValueError):
                    report.coverage(rows)
                with self.assertRaises(ValueError):
                    report.export(self.folder, "本地离线夹具", rows)
                self.assertEqual(report.verify_exports(self.folder), original)

    def test_adjacent_steps_can_share_a_frame_in_the_same_session(self):
        for phase in ("first", "replay"):
            self.rows[3][phase]["before"] = self.rows[0][phase]["after"]
        self.assertEqual(self.export(), report.verify_exports(self.folder))

    def test_alias_whitespace_is_rejected_like_the_offline_viewer(self):
        for alias in (" two ", "\ufefftwo", "\u0085two", "two\u001c"):
            for row in self.rows:
                if row["replay"]:
                    row["replay"]["session"] = alias
            with self.subTest(alias=alias), self.assertRaises(ValueError):
                self.export()

    def test_contract_and_status_mismatches(self):
        original = self.export()
        for bad in ({"unknown": True}, {"id": "F0007"}, {"id": "L99"}, {"steps": []},
                    {"id": "N1"}, {"steps": ["  "]}, {"runnable": 1}, {"status": "passed"},
                    {"first": None}, {"replay": None}, {"status": "blocked", "reason": " "},
                    {"status": "failed", "reason": "无失败断言"},
                    {"replay": dict(self.rows[0]["replay"], session="one")},
                    {"replay": dict(self.rows[0]["replay"], passed=1)}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                rows = deepcopy(self.rows)
                rows[0].update(bad)
                report.export(self.folder, "离线夹具", rows)
        for field, value in (("known", 20), ("verified", True)):
            altered = deepcopy(original)
            altered["coverage"][field] = value
            with self.assertRaises(ValueError):
                report.validate(altered)
        self.assertEqual(report.verify_exports(self.folder), original)

    def test_unsafe_path_and_tamper(self):
        first = self.rows[0]["first"]
        frame = first["before"]
        original = frame["name"]
        for name in ("../escape", "file:local", first["after"]["name"], "x\"onload"):
            frame["name"] = name
            with self.assertRaises(ValueError):
                self.export()
        frame["name"] = original
        self.export()
        for name in ("features.xlsx", "report.html", "cases.json", original + ".png", original + ".xml"):
            path = self.folder / name
            raw = path.read_bytes()
            path.write_bytes(raw + b"\n")
            with self.subTest(name=name), self.assertRaises(ValueError):
                report.verify_exports(self.folder)
            path.write_bytes(raw)
        path.unlink()
        with self.assertRaises(ValueError):
            self.export()
