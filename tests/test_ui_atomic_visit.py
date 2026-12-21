"""Route provenance and crash-consistent inventory; actual fixture subprocess."""
import json
import signal
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_ui_route_work as route_tests
from workbench.cli import parser
from workbench.ui_run import execute_ui
from workbench.ui_journal import Journal, rebuild


class AtomicVisitTests(unittest.TestCase):
    setUp = route_tests.RouteWorkTests.setUp
    run_cli = route_tests.RouteWorkTests.run_cli
    receipts = route_tests.RouteWorkTests.receipts
    routes = route_tests.RouteWorkTests.routes

    def suffix(self, folder, rows):
        # Keep a genuinely valid lagging checkpoint; alter only its suffix.
        checkpoint = (folder / "checkpoint.json").read_bytes()
        with (folder / "journal.jsonl").open("a") as stream:
            for kind, data in rows:
                count = len((folder / "journal.jsonl").read_text().splitlines())
                stream.write(json.dumps(dict(event_seq=count + 1, kind=kind, data=data)) + "\n")
                stream.flush()
        self.assertEqual(checkpoint, (folder / "checkpoint.json").read_bytes())
        return rebuild(folder / "journal.jsonl")

    def test_real_deep_scroll_cannot_complete_shallow_route(self):
        folder, _ = self.run_cli(self.routes(True), expected=2)
        rows = [json.loads(s) for s in (folder / "journal.jsonl").read_text().splitlines()]
        # Remove finish and create a valid checkpoint at that exact prefix.
        prefix = self.folder / "prefix"; prefix.mkdir()
        j = Journal(prefix)
        for row in rows[:-1]: j.append(row["kind"], **row["data"])
        j.append("coverage", status="failed", reason="prior_failure")
        j.close()
        deep = next(r["data"] for r in rows if r["kind"] == "coverage" and
                    r["data"].get("reason") == "viewport_observed" and
                    r["data"].get("path") == ["H", "R", "S", "P"])
        fake = {**deep, "path": ["H", "C", "P"], "depth": 3}
        report = self.suffix(prefix, [("coverage", fake), ("finish", {"complete": True})])
        self.assertEqual(report["failures"], 1)
        self.assertEqual(report["exit_code"], 2)
        self.assertIn({"reason": "journal_damaged"}, report["errors"])
        self.assertIn({"page": "P", "viewport": 1}, report["observed_viewports"])
        self.assertTrue(any(r.get("path") == ["H", "C", "P"] and r.get("viewport") == 1
                            for r in report["path_work"]))
        output = self.folder / "rebuilt"
        command = subprocess.run([sys.executable, "-m", "workbench", "rebuild-ui", "--journal",
                                  str(prefix / "journal.jsonl"), "--output", str(output)],
                                 capture_output=True, text=True, timeout=10)
        self.assertEqual(command.returncode, 2, command.stdout + command.stderr)
        self.assertEqual(json.loads((output / "ui-run.json").read_text()), report)
        self.assertEqual(sum(r["op"] == "tap" and r.get("edge") == "y" for r in self.receipts(folder)), 0)

    def interrupted(self, point):
        fixture = self.folder / "fixture.json"; fixture.write_text(json.dumps(self.routes(False)))
        args = parser().parse_args(["run", "--strategy", "dfs-v1", "--package", "com.example.fixture",
                                   "--ui-fixture", str(fixture), "--output", str(self.folder / "out")])
        original = Journal.append
        fired = []
        def append(journal, kind, **data):
            original(journal, kind, **data)
            if not fired and kind == "coverage" and data.get("path") == ["H", "C", "P"] and (
                    point == "observed" and data.get("reason") == "viewport_observed" or
                    point == "inventory" and data.get("reason") == "inventory" and data.get("control") == "y"):
                fired.append(True)
                signal.raise_signal(signal.SIGINT)
        with patch.object(Journal, "append", append):
            code, folder = execute_ui(args)
        self.assertEqual(fired, [True]); self.assertEqual(code, 2)
        report = json.loads((folder / "ui-run.json").read_text())
        self.assertEqual(report, rebuild(folder / "journal.jsonl"))
        self.assertTrue(any(r.get("control") == "y" and r.get("path") == ["H", "C", "P"]
                            for r in report["frontier"]))
        self.assertFalse(any(r["op"] == "tap" and r.get("edge") == "y" for r in self.receipts(folder)))

    def test_sigint_after_observation_retains_y(self):
        self.interrupted("observed")

    def test_sigint_after_inventory_retains_y(self):
        self.interrupted("inventory")

    def test_healthy_y_executes_once(self):
        folder, report = self.run_cli(self.routes(False))
        self.assertEqual(sum(r["op"] == "tap" and r.get("edge") == "y" for r in self.receipts(folder)), 1)
        self.assertEqual(report["frontier"], []); self.assertEqual(report["path_work"], [])

    def test_missing_inventory_and_wrong_route_remain_incomplete(self):
        folder, _ = self.run_cli(self.routes(False))
        original = [json.loads(s) for s in (folder / "journal.jsonl").read_text().splitlines()]
        for mode in ("missing", "wrong", "bad_type", "wrong_depth"):
            directory = self.folder / mode; directory.mkdir()
            rows = json.loads(json.dumps(original))
            for row in rows:
                d = row["data"]
                if row["kind"] == "coverage" and d.get("reason") == "viewport_observed":
                    if mode == "missing": d.pop("inventory", None)
                    if mode == "wrong": d["inventory"] = []
                    if mode == "bad_type": d["inventory"] = [None]
                    if mode == "wrong_depth": d["depth"] = 1
            (directory / "journal.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
            report = rebuild(directory / "journal.jsonl")
            self.assertEqual(report["exit_code"], 2, mode)
            self.assertTrue(report["pages"], mode)


if __name__ == "__main__": unittest.main()
