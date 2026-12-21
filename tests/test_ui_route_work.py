"""Independent counterexamples for the review of public S1 71f01888."""
import json
import unittest
import test_ui_s1 as helpers
from workbench.ui_journal import rebuild


class RouteWorkTests(unittest.TestCase):
    setUp = helpers.S1Tests.setUp
    run_cli = helpers.S1Tests.run_cli
    receipts = helpers.S1Tests.receipts

    def routes(self, change):
        fixture = helpers.graph({"H": ["L", "C", "R"], "L": ["M"], "M": ["P"],
            "C": ["P"], "R": ["S"], "S": ["P"], "P": [], "X": [], "Y": []})
        fixture["pages"]["H"]["views"][0]["controls"] = [helpers.edge(t, id=f"{i}_{t.lower()}")
                                                                          for i,t in enumerate(["L", "C", "R"])]
        fixture["pages"]["P"].update(same_page_scroll=True,
            views=[{"controls": [helpers.edge("X")]}, {"controls": [helpers.edge("Y")]}])
        if change:
            fixture["faults"] = dict(change_item_after_back=True, change_item_page="P")
        return fixture

    def test_deeper_inventory_does_not_erase_shallower_path_work(self):
        folder, report = self.run_cli(self.routes(True), expected=2)
        receipts = self.receipts(folder)
        self.assertFalse(any(r["op"] == "tap" and r.get("edge") == "y" for r in receipts))
        self.assertTrue(any(c.get("page") == "P" and c.get("viewport") == 1 and
                            c.get("path") == ["H", "C", "P"] and c.get("depth") == 3
                            for c in report["path_work"]))
        self.assertEqual(report, rebuild(folder / "journal.jsonl"))

    def test_healthy_same_routes_actually_click_y_once(self):
        folder, report = self.run_cli(self.routes(False))
        self.assertEqual(sum(r["op"] == "tap" and r.get("edge") == "y" for r in self.receipts(folder)), 1)
        self.assertFalse(report["path_work"])

    def test_legal_control_name_does_not_select_record_type(self):
        for identity in ("button", "__viewport__"):
            with self.subTest(identity=identity):
                fixture = helpers.graph({"H": ["A"], "A": []})
                fixture["pages"]["H"]["views"][0]["controls"] = [helpers.edge("A", id=identity, item="open_article")]
                folder, report = self.run_cli(fixture, extra=["--max-actions", "1"], expected=2)
                self.assertFalse(any(r["op"] == "tap" for r in self.receipts(folder)))
                self.assertTrue(any(c.get("control") == identity and c.get("item") == "open_article"
                                    for c in report["frontier"]))
                self.assertFalse(report["path_work"])

    def test_legacy_records_infer_from_event_contract_not_id(self):
        for change in (False, True):
            with self.subTest(change=change):
                folder, report = self.run_cli(self.routes(change), expected=2 if change else 0)
                legacy = self.folder / ("legacy-bad" if change else "legacy-good")
                legacy.mkdir()
                rows = [json.loads(line) for line in (folder / "journal.jsonl").read_text().splitlines()]
                for row in rows: row["data"].pop("record_type", None)
                (legacy / "journal.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
                rebuilt = rebuild(legacy / "journal.jsonl")
                self.assertEqual(rebuilt["exit_code"], report["exit_code"])
                self.assertEqual(bool(rebuilt["path_work"]), change)
        fixture = helpers.graph({"H": ["A"], "A": []})
        fixture["pages"]["H"]["views"][0]["controls"] = [helpers.edge("A", id="__viewport__", item="__viewport__")]
        folder, report = self.run_cli(fixture, extra=["--max-actions", "1"], expected=2)
        self.assertTrue(any(c.get("record_type") == "control" for c in report["frontier"]))
        self.assertFalse(report["path_work"])

    def test_bad_record_type_preserves_valid_prefix_and_failure(self):
        folder, _ = self.run_cli(helpers.graph({"H": []}))
        rows = [json.loads(line) for line in (folder / "journal.jsonl").read_text().splitlines()]
        rows = rows[:-1]
        rows.append(dict(event_seq=len(rows)+1, kind="coverage", data=dict(status="failed", reason="prior_failure")))
        rows.append(dict(event_seq=len(rows)+1, kind="coverage", data=dict(status="observed", record_type="invented")))
        damaged = self.folder / "damaged"; damaged.mkdir()
        (damaged / "journal.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
        report = rebuild(damaged / "journal.jsonl")
        self.assertEqual((report["exit_code"], len(report["pages"]), report["failures"]), (2, 1, 1))
