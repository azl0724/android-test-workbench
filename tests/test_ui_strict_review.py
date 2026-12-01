"""Stricter deadline, watchdog and provenance regressions using real pipes."""
import json
import threading
import time
import unittest
from unittest.mock import patch

import test_ui_s1 as helpers
from workbench.cli import execute, parser
from workbench.ui_dfs import Explorer
from workbench.ui_journal import Journal, rebuild
from workbench.ui_transport import FixtureTransport, Halt


class StrictReviewTests(unittest.TestCase):
    setUp = helpers.S1Tests.setUp
    run_cli = helpers.S1Tests.run_cli
    receipts = helpers.S1Tests.receipts

    def source(self):
        path = self.folder / "fixture.json"
        path.write_text(json.dumps(helpers.graph({"H": ["A"], "A": []})))
        return path

    def test_late_pipe_receipt_never_completes_dispatch(self):
        j = Journal(self.folder); j.append("start", package="com.example.fixture")
        offset = [0.0]
        clock = lambda: time.monotonic() + offset[0]
        t = FixtureTransport(self.source(), j, 10, 500, clock=clock)
        original = json.loads
        def cross_at_receipt(data, *args, **kwargs):
            result = original(data, *args, **kwargs)
            if isinstance(result, dict) and result.get("dispatch_id") == "1" and "result" in result:
                offset[0] += 11
                t.expire()
            return result
        try:
            with patch("workbench.ui_transport.json.loads", cross_at_receipt):
                with self.assertRaises(Halt):
                    t.request("tap", edge="a", item="A", semantic_context=["H", 0])
        finally:
            t.close(); j.append("finish", complete=False); j.close()
        r = rebuild(j.path)
        self.assertEqual(r["dispatches"]["1"]["status"], "execution_unknown")
        self.assertEqual(r["exit_code"], 2)
        self.assertTrue(any(x["op"] == "tap" for x in self.receipts(self.folder)))

    def test_watchdog_kills_process_while_cleanup_journal_still_blocked(self):
        j = Journal(self.folder); j.append("start", package="com.example.fixture")
        t = FixtureTransport(self.source(), j, 10, 500)
        t.request("restart")
        entered, release = threading.Event(), threading.Event()
        original = Journal.append
        failures = []
        def block(journal, kind, **data):
            if kind == "intent" and data.get("category") == "cleanup":
                entered.set(); release.wait(7)
            return original(journal, kind, **data)
        def close():
            try:
                t.close()
            except Exception as exc:
                failures.append(type(exc).__name__)
        try:
            with patch.object(Journal, "append", block):
                thread = threading.Thread(target=close)
                thread.start()
                self.assertTrue(entered.wait(2))
                until = time.monotonic() + 5.25
                while t.process.poll() is None and time.monotonic() < until:
                    time.sleep(0.02)
                self.assertIsNotNone(t.process.poll(), "child survived while journal was blocked")
                self.assertTrue(t.quarantined)
                self.assertFalse(release.is_set())
        finally:
            release.set(); thread.join(3); j.close()
            if t.process.poll() is None:
                t.process.kill(); t.process.wait()
        self.assertFalse(thread.is_alive())
        self.assertEqual(failures, [])
        self.assertIsNotNone(rebuild(j.path)["health_history"][-1]["watchdog_at"])

    def test_navigation_dispatch_cannot_be_replaced_by_observe(self):
        folder, report = self.run_cli(helpers.graph({"H": ["A"], "A": []}))
        path = folder / "journal.jsonl"
        rows = [json.loads(s) for s in path.read_text().splitlines()]
        # Valid lagging checkpoint covers start only; suffix still requires semantic checks.
        import hashlib
        first = path.read_bytes().splitlines(keepends=True)[0]
        (folder / "checkpoint.json").write_text(json.dumps(dict(
            event_seq=1, offset=len(first), prefix_sha256=hashlib.sha256(first).hexdigest())))
        observe = next(k for k, v in report["dispatches"].items() if v["intent"]["operation"] == "observe")
        for row in rows:
            if row["kind"] == "coverage" and row["data"].get("reason") == "navigation_reached":
                row["data"]["dispatch_id"] = observe
        # Keep the exact checkpoint-covered first line.
        path.write_bytes(first + b"".join((json.dumps(r, sort_keys=True) + "\n").encode() for r in rows[1:]))
        r = rebuild(path)
        self.assertEqual(r["exit_code"], 2)
        self.assertFalse(any(c["reason"] == "navigation_reached" for c in r["coverage"]))

    def test_wrong_destination_not_reported_as_navigation_reached(self):
        source = self.source()
        j = Journal(self.folder); j.append("start", package="com.example.fixture")
        t = FixtureTransport(source, j, 10, 500)
        original = t.request
        def wrong(op, **kwargs):
            response = original(op, **kwargs)
            if op == "tap":
                response = {**response, "page": "W"}
            return response
        t.request = wrong
        try:
            complete = Explorer(t, j, 4, 50).run("H")
        finally:
            t.close()
        j.append("finish", complete=complete); j.close()
        r = rebuild(j.path)
        self.assertEqual(r["exit_code"], 2)
        self.assertFalse(any(c["reason"] == "navigation_reached" for c in r["coverage"]))
        self.assertTrue(any(x["op"] == "tap" for x in self.receipts(self.folder)))
        self.assertTrue(any(c.get("actual_target") == "W" for c in r["coverage"]))

    def test_first_page_timeout_keeps_known_unvisited_viewport(self):
        fixture = helpers.graph({"H": []})
        fixture["pages"]["H"] = dict(same_page_scroll=True, views=[{"controls": []}, {"controls": []}])
        source = self.folder / "fixture.json"; source.write_text(json.dumps(fixture))
        args = parser().parse_args(["run", "--package", "com.example.fixture", "--strategy", "dfs-v1",
                                   "--ui-fixture", str(source), "--max-seconds", "0.35",
                                   "--output", str(self.folder / "out")])
        original = Journal.append
        def slow(journal, kind, **data):
            result = original(journal, kind, **data)
            if kind == "page": time.sleep(0.43)
            return result
        with patch.object(Journal, "append", slow):
            code, folder = execute(args)
        r = rebuild(folder / "journal.jsonl")
        self.assertEqual(code, 2)
        self.assertEqual([p["id"] for p in r["pages"]], ["H"])
        self.assertTrue(any(c.get("viewport") == 1 for c in r["frontier"]))
        self.assertFalse(any(x["op"] == "scroll" for x in self.receipts(folder)))

    def test_timely_receipt_stays_completed_when_persistence_crosses_deadline(self):
        j = Journal(self.folder); j.append("start", package="com.example.fixture")
        offset = [0.0]
        clock = lambda: time.monotonic() + offset[0]
        t = FixtureTransport(self.source(), j, 10, 500, clock=clock)
        original = Journal.append
        def delay(journal, kind, **data):
            if kind == "terminal" and data.get("dispatch_id") == "1":
                offset[0] += 11; t.expire()
            return original(journal, kind, **data)
        try:
            with patch.object(Journal, "append", delay):
                result = t.request("tap", edge="a", item="A", semantic_context=["H", 0])
                self.assertEqual(result["page"], "A")
                with self.assertRaisesRegex(Halt, "time_limit"):
                    t.check_business()
        finally:
            t.close(); j.append("finish", complete=False); j.close()
        self.assertEqual(rebuild(j.path)["dispatches"]["1"]["status"], "completed")
        self.assertEqual(t.decisions["1"], "completed")

    def test_unknown_terminal_cannot_be_upgraded_by_late_journal_record(self):
        j = Journal(self.folder); j.append("start", package="com.example.fixture")
        j.append("page", id="H", min_depth=1)
        j.append("coverage", page="H", status="failed", reason="existing_failure")
        j.append("intent", dispatch_id="one", category="user_action", operation="tap")
        j.append("terminal", dispatch_id="one", status="execution_unknown")
        j.append("terminal", dispatch_id="one", status="completed")
        j.append("finish", complete=True); j.close()
        r = rebuild(j.path)
        self.assertEqual((r["exit_code"], r["failures"], r["dispatches"]["one"]["status"]),
                         (2, 1, "execution_unknown"))

    def test_navigation_positive_matches_actual_tap_and_target(self):
        folder, r = self.run_cli(helpers.graph({"H": ["A"], "A": []}))
        nav = next(c for c in r["coverage"] if c["reason"] == "navigation_reached")
        d = r["dispatches"][nav["dispatch_id"]]
        self.assertEqual(d["intent"]["operation"], "tap")
        self.assertEqual(d["intent"]["source"], ["H", 0])
        self.assertEqual(d["intent"]["action"], {"edge": "a", "item": "A"})
        self.assertEqual(d["terminal"]["observation"]["page"], "A")
        self.assertEqual(d["terminal"]["receipt"]["source_page"], "H")
        self.assertTrue(d["terminal"]["receipt"]["executed"])
        self.assertTrue(any(x["dispatch_id"] == nav["dispatch_id"] and x["op"] == "tap"
                            for x in self.receipts(folder)))

    def test_item_source_and_target_mismatches_preserve_existing_facts(self):
        folder, _ = self.run_cli(helpers.graph({"H": ["A"], "A": []}))
        path = folder / "journal.jsonl"
        original = [json.loads(s) for s in path.read_text().splitlines()]
        import hashlib
        for field, value in (("item", "wrong"), ("page", "W"), ("viewport", 9), ("target", "W")):
            with self.subTest(field=field):
                rows = json.loads(json.dumps(original))
                for row in rows:
                    if row["kind"] == "coverage" and row["data"].get("reason") == "navigation_reached":
                        row["data"][field] = value
                wire = [(json.dumps(row, sort_keys=True)+"\n").encode() for row in rows]
                path.write_bytes(b"".join(wire))
                (folder / "checkpoint.json").write_text(json.dumps(dict(event_seq=1, offset=len(wire[0]),
                    prefix_sha256=hashlib.sha256(wire[0]).hexdigest())))
                r = rebuild(path)
                self.assertEqual(r["exit_code"], 2)
                self.assertEqual(len(r["pages"]), 2)
                self.assertFalse(any(c["reason"] == "navigation_reached" for c in r["coverage"]))

    def test_restart_only_cannot_prove_navigation(self):
        folder, r = self.run_cli(helpers.graph({"H": []}))
        restart = next(k for k,d in r["dispatches"].items() if d["intent"]["operation"] == "restart")
        path = folder / "journal.jsonl"
        rows = [json.loads(s) for s in path.read_text().splitlines()]
        forged = dict(kind="coverage", data=dict(page="H", viewport=0, control="a", item="A", target="A",
                      status="operated", reason="navigation_reached", dispatch_id=restart))
        rows.insert(-1, forged)
        import hashlib
        for i,row in enumerate(rows, 1): row["event_seq"] = i
        wire = [(json.dumps(row, sort_keys=True)+"\n").encode() for row in rows]
        path.write_bytes(b"".join(wire))
        (folder / "checkpoint.json").write_text(json.dumps(dict(event_seq=1, offset=len(wire[0]),
            prefix_sha256=hashlib.sha256(wire[0]).hexdigest())))
        result = rebuild(path)
        self.assertEqual(result["exit_code"], 2)
        self.assertFalse(any(c["reason"] == "navigation_reached" for c in result["coverage"]))
        self.assertFalse(any(x["op"] == "tap" for x in self.receipts(folder)))


if __name__ == "__main__":
    unittest.main()
