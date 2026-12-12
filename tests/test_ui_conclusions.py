"""Conclusion provenance and archival of timely observations over real pipes."""
import hashlib
import json
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import test_ui_s1 as helpers
from workbench.cli import execute, parser
from workbench.ui_journal import Journal, rebuild
from workbench.ui_transport import FixtureTransport


class ConclusionTests(unittest.TestCase):
    setUp = helpers.S1Tests.setUp
    run_cli = helpers.S1Tests.run_cli
    receipts = helpers.S1Tests.receipts

    def suffix(self, folder, data, prior_failure=True):
        path = folder / "journal.jsonl"
        lines = path.read_bytes().splitlines(keepends=True)
        rows = [json.loads(line) for line in lines]
        # An authentic, lagging checkpoint; only the subsequent conclusion changes.
        (folder / "checkpoint.json").write_text(json.dumps(dict(event_seq=1,
            offset=len(lines[0]), prefix_sha256=hashlib.sha256(lines[0]).hexdigest())))
        if prior_failure:
            rows.insert(-1, dict(kind="coverage", data=dict(status="failed", reason="prior_failure")))
        rows.insert(-1, dict(kind="coverage", data=data))
        for seq, row in enumerate(rows, 1): row["event_seq"] = seq
        path.write_bytes(lines[0] + b"".join((json.dumps(r)+"\n").encode() for r in rows[1:]))
        return path

    def test_observed_navigation_cannot_reference_restart(self):
        folder, _ = self.run_cli(helpers.graph({"H": []}))
        path = self.suffix(folder, dict(page="H", viewport=0, control="a", item="A", target="A",
            status="observed", reason="navigation_reached", dispatch_id="1"))
        result = rebuild(path)
        self.assertEqual(result["exit_code"], 2)
        self.assertEqual(result["failures"], 1)
        self.assertEqual(len(result["pages"]), 1)
        self.assertFalse(any(c.get("reason") == "navigation_reached" for c in result["coverage"]))
        self.assertEqual([r["op"] for r in self.receipts(folder)], ["restart", "close"])

    def test_observed_navigation_without_failure_never_reports_success(self):
        folder, _ = self.run_cli(helpers.graph({"H": []}))
        path = self.suffix(folder, dict(page="H", viewport=0, control="a", item="A", target="A",
            status="observed", reason="navigation_reached", dispatch_id="1"), prior_failure=False)
        self.assertEqual(rebuild(path)["exit_code"], 2)

    def viewport_suffix(self, missing=False):
        fixture = helpers.graph({"H": []})
        fixture["pages"]["H"].update(same_page_scroll=True, views=[{"controls": []}, {"controls": []}])
        folder, _ = self.run_cli(fixture, extra=["--max-actions", "1"], expected=2)
        data = dict(page="H", viewport=1, control="__viewport__", item="__viewport__",
                    status="observed", reason="viewport_observed", dispatch_id="1")
        if missing: del data["viewport"]
        path = self.suffix(folder, data)
        result = rebuild(path)
        self.assertEqual((result["exit_code"], len(result["pages"]), result["failures"]), (2, 1, 1))
        self.assertTrue(any(c.get("viewport") == 1 for c in result["frontier"]))
        self.assertTrue(any(c["reason"] == "journal_damaged" for c in result["errors"]))
        proc = subprocess.run([sys.executable, "-m", "workbench", "rebuild-ui", "--journal", str(path),
                               "--output", str(self.folder / "rebuilt")], capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertEqual(json.loads((self.folder / "rebuilt/ui-run.json").read_text()), result)

    def test_unmatched_viewport_keeps_pending(self):
        self.viewport_suffix()

    def test_missing_viewport_retains_valid_prefix_and_cli_report(self):
        self.viewport_suffix(missing=True)

    def delayed_terminal(self, tap):
        fixture = helpers.graph({"H": ["A"] if tap else [], "A": []})
        name = "A" if tap else "H"
        fixture["pages"][name].update(same_page_scroll=True, views=[{"controls": []}, {"controls": []}])
        source = self.folder / "fixture.json"; source.write_text(json.dumps(fixture))
        args = parser().parse_args(["run", "--package", "com.example.fixture", "--strategy", "dfs-v1",
            "--ui-fixture", str(source), "--max-seconds", "0.35", "--output", str(self.folder / "out")])
        original = Journal.append
        delayed = []
        transports = []
        loads = json.loads
        def factory(*args, **kwargs):
            transport = FixtureTransport(*args, **kwargs)
            transports.append(transport)
            return transport
        def near_deadline(data, *args, **kwargs):
            result = loads(data, *args, **kwargs)
            if (isinstance(result, dict) and "result" in result and
                    result.get("receipt", {}).get("operation") == ("tap" if tap else "restart")):
                time.sleep(max(0, transports[0].deadline - 0.025 - time.monotonic()))
            return result
        def slow(journal, kind, **data):
            if (kind == "terminal" and data.get("status") == "completed" and
                    data.get("receipt", {}).get("operation") == ("tap" if tap else "restart")):
                delayed.append(data)
                time.sleep(0.43)
            return original(journal, kind, **data)
        with patch.object(Journal, "append", slow), patch("workbench.ui_run.FixtureTransport", factory), \
                patch("workbench.ui_transport.json.loads", near_deadline):
            code, folder = execute(args)
        r = rebuild(folder / "journal.jsonl")
        self.assertEqual(code, 2)
        self.assertEqual(len(delayed), 1)
        self.assertLess(delayed[0]["decided_at"], transports[0].deadline)
        self.assertGreaterEqual(delayed[0]["decided_at"], transports[0].deadline - 0.03)
        self.assertIn(name, [p["id"] for p in r["pages"]])
        self.assertTrue(any(c.get("page") == name and c.get("viewport") == 1 for c in r["frontier"]))
        self.assertEqual(json.loads((folder / "ui-run.json").read_text()), r)
        self.assertEqual([x["op"] for x in self.receipts(folder)],
                         ["restart", "observe", "tap", "close"] if tap else ["restart", "close"])
        if tap:
            self.assertTrue(any(c.get("reason") == "navigation_reached" for c in r["coverage"]))

    def test_timely_home_survives_slow_terminal(self):
        self.delayed_terminal(False)

    def test_timely_tap_destination_survives_slow_terminal(self):
        self.delayed_terminal(True)

    def test_real_scroll_observation_clears_pending(self):
        fixture = helpers.graph({"H": []})
        fixture["pages"]["H"].update(same_page_scroll=True, views=[{"controls": []}, {"controls": []}])
        folder, r = self.run_cli(fixture)
        observed = next(c for c in r["coverage"] if c.get("reason") == "viewport_observed")
        dispatch = r["dispatches"][observed["dispatch_id"]]
        self.assertEqual(dispatch["terminal"]["observation"]["viewport"], 1)
        self.assertEqual(r["frontier"], [])
        self.assertTrue(any(x["op"] == "scroll" for x in self.receipts(folder)))

    def test_viewport_page_and_index_must_match_real_scroll(self):
        fixture = helpers.graph({"H": []})
        fixture["pages"]["H"].update(same_page_scroll=True, views=[{"controls": []}, {"controls": []}])
        for field, value in (("page", "W"), ("viewport", 2), ("dispatch_id", "1")):
            with self.subTest(field=field):
                folder, r = self.run_cli(fixture)
                observed = dict(next(c for c in r["coverage"] if c.get("reason") == "viewport_observed"))
                observed[field] = value
                result = rebuild(self.suffix(folder, observed))
                self.assertEqual((result["exit_code"], result["failures"]), (2, 1))
                self.assertTrue(any(c.get("reason") == "viewport_evidence_missing" for c in result["coverage"]))
