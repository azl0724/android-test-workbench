"""Independent regression counterexamples from the S1 review."""
import hashlib
import json
import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch

import test_ui_s1 as helpers
from workbench.cli import execute, parser
from workbench.ui_journal import Journal, rebuild
from workbench.ui_transport import FixtureTransport


class ReviewTests(unittest.TestCase):
    setUp = helpers.S1Tests.setUp
    run_cli = helpers.S1Tests.run_cli
    receipts = helpers.S1Tests.receipts

    def fixture_file(self, fixture):
        path = self.folder / "fixture.json"
        path.write_text(json.dumps(fixture))
        return path

    def test_confirmed_same_page_scroll_limit_is_incomplete(self):
        fixture = helpers.graph({"H": []})
        fixture["pages"]["H"] = dict(same_page_scroll=True, views=[{"controls": []} for _ in range(12)])
        fixture["pages"]["H"]["views"][-1]["controls"] = [helpers.edge("H", kind="display")]
        folder, report = self.run_cli(fixture, ["--max-depth", "1"], expected=2)
        self.assertTrue(any(r.get("viewport") == 11 for r in report["frontier"]))
        self.assertEqual(sum(r["op"] == "scroll" for r in self.receipts(folder)), 10)

    def test_known_viewport_retained_before_budget_exhaustion(self):
        fixture = helpers.graph({"H": []})
        fixture["pages"]["H"] = dict(same_page_scroll=True, views=[{"controls": []}, {"controls": []}])
        _, report = self.run_cli(fixture, ["--max-actions", "1"], expected=2)
        self.assertTrue(any(r.get("viewport") == 1 for r in report["frontier"]))

    def test_inventory_after_last_request_crosses_business_deadline(self):
        source = self.fixture_file(helpers.graph({"H": []}))
        args = parser().parse_args(["run", "--package", "com.example.fixture", "--strategy", "dfs-v1",
                                   "--ui-fixture", str(source), "--max-seconds", "0.4",
                                   "--output", str(self.folder / "out")])
        original = Journal.append
        def slow(journal, kind, **data):
            result = original(journal, kind, **data)
            if kind == "page":
                time.sleep(0.5)
            return result
        with patch.object(Journal, "append", slow):
            code, folder = execute(args)
        self.assertEqual(code, 2)
        self.assertFalse(rebuild(folder / "journal.jsonl")["complete"])

    def test_cleanup_absolute_deadline_checked_after_durable_intent(self):
        source = self.fixture_file(helpers.graph({"H": []}))
        offset = [0.0]
        clock = lambda: time.monotonic() + offset[0]
        j = Journal(self.folder)
        t = FixtureTransport(source, j, 10, 500, clock=clock)
        t.request("restart")
        original = Journal.append
        write = os.write
        sent_cleanup = []
        def actual_write(fd, data):
            count = write(fd, data)
            if b'"op":"close"' in data and count:
                sent_cleanup.append(count)
            return count
        def slow(journal, kind, **data):
            result = original(journal, kind, **data)
            if kind == "intent" and data.get("category") == "cleanup":
                offset[0] += 6
            return result
        try:
            with patch.object(Journal, "append", slow), patch("workbench.ui_transport.os.write", actual_write):
                t.close()
        finally:
            j.close()
        self.assertFalse(any(r["op"] == "close" for r in self.receipts(self.folder)))
        self.assertEqual(sent_cleanup, [])
        self.assertTrue(t.quarantined)

    def test_stack_skip_is_not_operated_and_later_path_can_expand(self):
        fixture = helpers.graph({"H": ["A", "B"], "A": ["X"], "B": ["X"], "X": ["A"]})
        folder, report = self.run_cli(fixture)
        page, stack, count = "H", [], 0
        for r in self.receipts(folder):
            if r["op"] == "restart":
                page, stack = "H", []
            elif r["op"] == "tap":
                if page == "X" and r["item"] == "A":
                    count += 1
                stack.append(page)
                page = next(e["target"] for e in fixture["pages"][page]["views"][0]["controls"]
                            if e["id"] == r["edge"])
            elif r["op"] == "back":
                page = stack.pop() if stack else "H"
        self.assertEqual(count, 1)
        operated = [c for c in report["coverage"] if c.get("page") == "X" and c.get("control") == "a"
                    and c["status"] == "operated"]
        self.assertTrue(operated)
        self.assertTrue(all(c.get("dispatch_id") for c in operated))

    def test_foreign_window_never_receives_back(self):
        fixture = helpers.graph({"H": ["F", "S"], "F": [], "S": []})
        fixture["pages"]["F"]["foreign"] = True
        folder, report = self.run_cli(fixture, expected=2)
        receipts = self.receipts(folder)
        ix = next(i for i, r in enumerate(receipts) if r.get("item") == "F")
        self.assertEqual(receipts[ix + 1]["op"], "restart")
        self.assertIn("S", [p["id"] for p in report["pages"]])

    def test_checkpoint_digest_mismatch_is_not_success(self):
        j = Journal(self.folder)
        j.append("start", package="com.example.fixture")
        j.append("page", id="A", min_depth=1)
        j.append("finish", complete=True)
        j.close()
        raw = j.path.read_bytes().replace(b'"id": "A"', b'"id": "B"')
        j.path.write_bytes(raw)
        self.assertEqual(rebuild(j.path)["exit_code"], 2)

    def test_finish_only_is_not_success(self):
        j = Journal(self.folder); j.append("finish", complete=True); j.close()
        self.assertEqual(rebuild(j.path)["exit_code"], 2)

    def test_damaged_suffix_preserves_valid_page_and_failure(self):
        j = Journal(self.folder)
        j.append("start", package="com.example.fixture")
        j.append("page", id="A", min_depth=1)
        j.append("coverage", page="A", status="failed", reason="assertion")
        j.append("coverage", page=[], status="failed", reason="bad_type")
        j.append("finish", complete=True)
        j.close()
        r = rebuild(j.path)
        self.assertEqual((r["exit_code"], len(r["pages"]), r["failures"]), (2, 1, 1))

    def test_branch_restore_failure_preserves_healthy_ancestor_sibling(self):
        fixture = helpers.graph({"H": ["P", "S"], "P": ["X", "Y"], "S": [], "X": [], "Y": []})
        fixture["faults"] = {"change_item_after_back": True, "change_item_page": "P"}
        folder, r = self.run_cli(fixture, expected=2)
        self.assertTrue(any(v.get("item") == "S" for v in self.receipts(folder)))
        self.assertIn("S", [p["id"] for p in r["pages"]])

    def test_explicit_home_anchor_requires_observed_match(self):
        fixture = helpers.graph({"Welcome": []}); fixture["home"] = "Welcome"
        _, r = self.run_cli(fixture, expected=2, config={"start": {"anchor": {"id": "com.example.fixture:id/home_title"}}})
        self.assertEqual(r["pages"], [])

    def test_observed_home_anchor_positive_and_mismatch(self):
        fixture = helpers.graph({"H": []})
        config = {"start": {"anchor": {"id": "com.example.fixture:id/home_title"}}}
        fixture["pages"]["H"]["anchors"] = ["com.example.fixture:id/welcome_title"]
        _, r = self.run_cli(fixture, expected=2, config=config)
        self.assertEqual(r["pages"], [])
        fixture["pages"]["H"]["anchors"] = ["com.example.fixture:id/home_title"]
        _, r = self.run_cli(fixture, config=config)
        self.assertEqual([p["id"] for p in r["pages"]], ["H"])

    def test_foreign_window_without_recovery_permission_stops_actions(self):
        fixture = helpers.graph({"H": ["F", "S"], "F": [], "S": []})
        fixture["pages"]["F"]["foreign"] = True
        fixture["faults"] = {"deny_target_recovery": True}
        folder, r = self.run_cli(fixture, expected=2)
        receipts = self.receipts(folder)
        ix = next(i for i, row in enumerate(receipts) if row.get("item") == "F")
        self.assertEqual([row["op"] for row in receipts[ix + 1:]], ["close"])
        self.assertTrue(r["frontier"])

    def test_two_confirmed_viewports_positive(self):
        fixture = helpers.graph({"H": []})
        fixture["pages"]["H"] = dict(same_page_scroll=True, views=[{"controls": []}, {"controls": []}])
        folder, r = self.run_cli(fixture, ["--max-depth", "1"])
        self.assertEqual(r["frontier"], [])
        self.assertEqual(sum(x["op"] == "scroll" for x in self.receipts(folder)), 1)

    def test_known_operation_requires_completed_dispatch_on_rebuild(self):
        j = Journal(self.folder)
        j.append("start", package="com.example.fixture")
        j.append("page", id="A", min_depth=1)
        j.append("coverage", page="A", status="operated", dispatch_id="absent", reason="known_expansion")
        j.append("finish", complete=True)
        j.close()
        r = rebuild(j.path)
        self.assertEqual(r["exit_code"], 2)
        self.assertFalse(any(c["status"] == "operated" for c in r["coverage"]))

    def test_lagging_checkpoint_digest_positive(self):
        j = Journal(self.folder)
        j.append("start", package="com.example.fixture")
        j.append("page", id="A", min_depth=1)
        cp = (self.folder / "checkpoint.json").read_bytes()
        j.append("finish", complete=True)
        j.close()
        (self.folder / "checkpoint.json").write_bytes(cp)
        r = rebuild(j.path)
        self.assertEqual((r["exit_code"], len(r["pages"])), (0, 1))

    def test_final_business_commit_crosses_deadline(self):
        source = self.fixture_file(helpers.graph({"H": []}))
        args = parser().parse_args(["run", "--package", "com.example.fixture", "--strategy", "dfs-v1",
                                   "--ui-fixture", str(source), "--max-seconds", "0.4",
                                   "--output", str(self.folder / "out")])
        original = Journal.append
        def slow(journal, kind, **data):
            result = original(journal, kind, **data)
            if kind == "business_finish":
                time.sleep(0.5)
            return result
        with patch.object(Journal, "append", slow):
            code, folder = execute(args)
        self.assertEqual(code, 2)
        self.assertFalse(rebuild(folder / "journal.jsonl")["complete"])


if __name__ == "__main__":
    unittest.main()
