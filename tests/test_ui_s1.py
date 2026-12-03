"""S1 offline acceptance: real CLI, real isolated worker, no devices or network."""
import copy
import json
from pathlib import Path
import subprocess
import signal
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from workbench.android import AndroidDevice
from workbench.cli import execute, parser
from workbench.ui_journal import Journal, rebuild, reduce_events
from workbench.ui_transport import FixtureTransport, Halt


ROOT = Path(__file__).resolve().parents[1]


def edge(target, id=None, item=None, kind="navigation"):
    return dict(id=id or target.lower(), item=item or target, target=target, kind=kind)


def graph(links):
    return dict(schema="synthetic-ui/1", home="H", pages={
        p: {"views": [{"controls": [edge(t) for t in targets]}]} for p, targets in links.items()})


def verified_empty_page(journal, page="H"):
    """A valid observation prefix for storage-only tests (no user action)."""
    journal.append("intent", dispatch_id="home", operation="restart",
                   category="observation", source=None, action={})
    journal.append("terminal", dispatch_id="home", status="completed",
                   observation=dict(allowed=True, page=page, viewport=0,
                                    controls=[], views=1, same_page_scroll=True),
                   receipt=dict(operation="restart", executed=True, source_page=page,
                                source_viewport=0, source_path=[page], destination_path=[page]))
    journal.append("page", id=page, min_depth=1, viewport=0, dispatch_id="home",
                   path=[page], inventory=[], identity_version="legacy",
                   signature="verified-storage-fixture", pending_viewports=[])


class S1Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.folder = Path(self.tmp)

    def run_cli(self, fixture=None, extra=(), expected=0, config=None):
        before = set((self.folder / "out").glob("ui-*/ui-run.json"))
        args = [sys.executable, "-m", "workbench", "run", "--package", "com.example.fixture",
                "--strategy", "dfs-v1", "--output", str(self.folder / "out")]
        if fixture is not None:
            f = self.folder / "fixture.json"
            f.write_text(json.dumps(fixture))
            args += ["--ui-fixture", str(f)]
        if config is not None:
            f = self.folder / "task.json"
            f.write_text(json.dumps(config))
            args += ["--task-config", str(f)]
        result = subprocess.run([*args, *extra], capture_output=True, text=True, timeout=10, cwd=ROOT)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        outputs = sorted(set((self.folder / "out").glob("ui-*/ui-run.json")) - before,
                         key=lambda p: p.stat().st_mtime_ns)
        if not outputs:
            return None, result
        path = outputs[-1]
        data = json.loads(path.read_text())
        self.assertEqual(data["exit_code"], expected)
        self.assertEqual(data, rebuild(path.parent / "journal.jsonl"))
        return path.parent, data

    def receipts(self, folder):
        path = folder / "fixture-receipts.jsonl"
        return [json.loads(s) for s in path.read_text().splitlines()] if path.exists() else []

    def test_five_levels_cycle_and_sibling(self):
        fixture = json.loads((ROOT / "examples/ui-five-level.json").read_text())
        folder, data = self.run_cli(fixture)
        self.assertEqual([p["id"] for p in data["pages"]], ["H", "A", "B", "C", "S"])
        self.assertEqual([p["min_depth"] for p in data["pages"]], [1, 2, 3, 4, 2])
        self.assertFalse(any(r.get("edge") == "d" for r in self.receipts(folder)))
        self.assertTrue(any(c["reason"] == "cycle" for c in data["coverage"]))
        self.assertEqual(data["business_rate"], "无可判定用例")

    def test_shallow_revisit_propagates_through_known_edge(self):
        fixture = graph({"H": ["A", "X"], "A": ["X"], "X": ["Y"], "Y": ["Z"], "Z": []})
        folder, data = self.run_cli(fixture)
        self.assertEqual(next(p["min_depth"] for p in data["pages"] if p["id"] == "Z"), 4)
        self.assertEqual(sum(r.get("edge") == "y" for r in self.receipts(folder)), 2)
        self.assertTrue(any(d["intent"]["category"] == "framework_revisit" for d in data["dispatches"].values()))

    def test_depth_one_sends_no_navigation_or_unconfirmed_scroll(self):
        fixture = graph({"H": ["A"], "A": []})
        fixture["pages"]["H"]["views"].append({"controls": [edge("A")]})
        folder, data = self.run_cli(fixture, ["--max-depth", "1"])
        self.assertEqual(len(data["pages"]), 1)
        self.assertFalse(any(r["op"] in {"tap", "scroll"} for r in self.receipts(folder)))

    def test_confirmed_scroll_and_back_restore_item(self):
        fixture = graph({"H": [], "A": [], "B": []})
        fixture["pages"]["H"] = dict(same_page_scroll=True, views=[
            {"controls": [edge("A", id="row", item="itemA")]},
            {"controls": [edge("B", id="row", item="itemB")]}])
        fixture["faults"] = {"back_to_top": True}
        folder, data = self.run_cli(fixture)
        self.assertEqual({p["id"]: p["min_depth"] for p in data["pages"]}, {"H": 1, "A": 2, "B": 2})
        self.assertEqual([r["item"] for r in self.receipts(folder) if r["op"] == "tap"], ["itemA", "itemB"])

    def test_page_limit_preserves_frontier(self):
        folder, data = self.run_cli(graph({"H": ["A"], "A": []}), ["--max-pages", "1"], 2)
        self.assertTrue(any(c["reason"] == "page_limit" and c["control"] == "a" for c in data["coverage"]))
        self.assertFalse(any(r["op"] == "tap" for r in self.receipts(folder)))

    def test_operation_limit_and_cleanup_separate(self):
        _, data = self.run_cli(graph({"H": ["A"], "A": []}), ["--max-actions", "1"], 2)
        self.assertEqual(data["operations"], 1)
        self.assertEqual(data["cleanup_operations"], 1)

    def test_fsync_cross_deadline_zero_bottom_requests(self):
        fixture = graph({"H": []})
        fixture["faults"] = {"cross_deadline_request": 1}
        folder, data = self.run_cli(fixture, expected=2)
        self.assertFalse([r for r in self.receipts(folder) if r["op"] != "close"])
        row = data["dispatches"]["1"]
        self.assertEqual(row["status"], "not_sent_deadline")
        self.assertEqual(data["operations"], 1)
        self.assertGreater(row["terminal"]["final_check_at"] - row["intent"]["deadline"], 0.009)
        self.assertLessEqual(row["intent"]["deadline"] - row["intent"]["precheck_at"], 0.0021)
        self.assertGreater(row["intent"]["deadline"] - row["intent"]["precheck_at"], 0)
        self.assertIsNotNone(row["terminal"]["revoked_at"])

    def test_queue_cross_deadline_zero_bottom_requests(self):
        fixture = graph({"H": []})
        fixture["faults"] = {"queue_cross_request": 1}
        folder, data = self.run_cli(fixture, expected=2)
        self.assertEqual(data["dispatches"]["1"]["status"], "not_sent_deadline")
        self.assertFalse([r for r in self.receipts(folder) if r["op"] != "close"])

    def test_real_hung_process_unknown_and_isolated(self):
        fixture = graph({"H": []})
        fixture["faults"] = {"hang_request": 1, "hang_cleanup": True}
        started = time.monotonic()
        folder, data = self.run_cli(fixture, ["--max-seconds", "0.4"], 2)
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(data["health"], "quarantined")
        self.assertEqual(data["dispatches"]["1"]["status"], "execution_unknown")
        self.assertEqual([r["op"] for r in self.receipts(folder)], ["restart"])

    def test_foreign_window_no_content_artifacts(self):
        fixture = graph({"H": []})
        fixture["faults"] = {"foreign_request": 1}
        folder, data = self.run_cli(fixture, expected=2)
        self.assertEqual(data["pages"], [])
        self.assertEqual(list(folder.rglob("*.png")) + list(folder.rglob("*.xml")), [])
        self.assertEqual(data["errors"][0]["reason"], "window_out_of_scope")

    def test_unknown_and_write_actions_blocked_sibling_continues(self):
        fixture = graph({"H": ["A", "B"], "A": [], "B": []})
        fixture["pages"]["H"]["views"][0]["controls"][0]["kind"] = "write"
        folder, data = self.run_cli(fixture, expected=2)
        self.assertEqual([r["item"] for r in self.receipts(folder) if r["op"] == "tap"], ["B"])
        self.assertIn("B", [p["id"] for p in data["pages"]])

    def test_real_driver_denied_before_any_io(self):
        with patch("workbench.android.adb") as adb, patch("workbench.android.api") as api:
            with self.assertRaisesRegex(RuntimeError, "lifecycle"):
                AndroidDevice("com.example.fixture").__enter__()
            adb.assert_not_called()
            api.assert_not_called()
        _, data = self.run_cli(expected=2)
        self.assertEqual(data["errors"][0]["session_create_calls"], 0)

    def test_legacy_real_driver_denied_old_schema_preserved(self):
        args = parser().parse_args(["run", "--package", "com.example.fixture", "--max-depth", "0",
                                    "--max-actions", "0", "--output", str(self.folder)])
        with patch("workbench.android.adb") as adb, patch("workbench.android.api") as api:
            code, folder = execute(args)
            adb.assert_not_called()
            api.assert_not_called()
        self.assertEqual(code, 2)
        self.assertEqual(json.loads((folder / "report.json").read_text())["schema"], 1)

    def test_cli_conflicts_and_unsupported_inputs(self):
        fixture = graph({"H": []})
        for extra, cfg in [(["--max-depth", "5"], None), (["--check-saved-item", "Synthetic"], None),
                           (["--rules", "unused.json"], None), ([], {"data_scope": "dedicated_test_data"}),
                           (["--max-depth", "2"], {"limits": {"max_depth": 3}}),
                           ([], {"unknown": True})]:
            with self.subTest(extra=extra, config=cfg):
                self.run_cli(fixture, extra, 2, cfg)
        for args in [["--max-seconds", "2"], ["--task-config", "unused.json"]]:
            result = subprocess.run([sys.executable, "-m", "workbench", "run", "--package", "com.example.fixture",
                                     *args], cwd=ROOT, capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 2)

    def test_checkpoint_stale_completion_and_residual_tail(self):
        j = Journal(self.folder)
        j.append("start", package="com.example.fixture")
        verified_empty_page(j)
        j.append("intent", dispatch_id="one", semantic_step_id="tap", category="user_action")
        stale = (self.folder / "checkpoint.json").read_bytes()
        j.append("terminal", dispatch_id="one", status="completed")
        j.append("finish", complete=True)
        j.close()
        (self.folder / "checkpoint.json").write_bytes(stale)
        a = rebuild(j.path)
        self.assertEqual(a, rebuild(j.path))
        # One observation plus one action, including the replayed completion.
        self.assertEqual((a["operations"], a["exit_code"]), (2, 0))
        with j.path.open("ab") as f:
            f.write(b'{"event_seq":')
        self.assertEqual(rebuild(j.path)["exit_code"], 2)

    def test_failure_and_interruption_truth_table(self):
        def events(*rows):
            return [dict(event_seq=i, kind=k, data=d) for i, (k, d) in enumerate(rows, 1)]
        complete = events(("coverage", {"status": "failed"}), ("finish", {"complete": True}))
        self.assertEqual(reduce_events(complete)["exit_code"], 1)
        interrupted = complete + events(("error", {"reason": "interrupted"}))
        r = reduce_events(interrupted)
        self.assertEqual((r["exit_code"], r["failures"]), (2, 1))

    def test_intent_only_and_conflicting_duplicate(self):
        j = Journal(self.folder)
        j.append("start", package="com.example.fixture")
        j.append("intent", dispatch_id="one", semantic_step_id="tap", category="user_action")
        j.append("finish", complete=True)
        j.close()
        r = rebuild(j.path)
        self.assertEqual((r["operations"], r["exit_code"]), (1, 2))
        self.assertEqual(r["dispatches"]["one"]["status"], "execution_unknown")

    def test_conflicting_terminal_and_sequence_corruption(self):
        j = Journal(self.folder)
        j.append("start", package="com.example.fixture")
        j.append("intent", dispatch_id="one", category="user_action")
        j.append("terminal", dispatch_id="one", status="completed")
        j.append("terminal", dispatch_id="one", status="not_sent_deadline")
        j.append("finish", complete=True)
        j.close()
        self.assertEqual(rebuild(j.path)["exit_code"], 2)
        rows = j.path.read_text().splitlines()
        damaged = json.loads(rows[0]); damaged["event_seq"] = 3
        j.path.write_text(json.dumps(damaged) + "\n")
        self.assertEqual(rebuild(j.path)["exit_code"], 2)

    def test_duplicate_completion_counted_once(self):
        j = Journal(self.folder)
        j.append("start", package="com.example.fixture")
        verified_empty_page(j)
        j.append("intent", dispatch_id="one", category="user_action")
        j.append("terminal", dispatch_id="one", status="completed")
        j.append("terminal", dispatch_id="one", status="completed")
        j.append("finish", complete=True)
        j.close()
        r = rebuild(j.path)
        # The duplicate terminal adds no debit to the observation + action.
        self.assertEqual((r["operations"], r["exit_code"]), (2, 0))

    def test_fourth_layer_unknown_pager_not_sent(self):
        fixture = graph({"H": ["A"], "A": ["B"], "B": ["C"], "C": ["D"], "D": []})
        fixture["pages"]["C"]["views"].append({"controls": [edge("D")]})
        folder, _ = self.run_cli(fixture)
        self.assertFalse(any(r["op"] == "scroll" or r.get("edge") == "d" for r in self.receipts(folder)))

    def test_back_item_reuse_mismatch_never_clicks_next_row(self):
        fixture = graph({"H": ["A", "B"], "A": [], "B": []})
        fixture["faults"] = {"change_item_after_back": True}
        folder, data = self.run_cli(fixture, expected=2)
        self.assertEqual([r["item"] for r in self.receipts(folder) if r["op"] == "tap"], ["A"])
        self.assertTrue(any(e["reason"] == "restore_unverified" for e in data["errors"]))
        self.assertLessEqual(sum(r["op"] == "restart" for r in self.receipts(folder)), 3)

    def test_foreign_branch_recovers_and_other_branch_runs(self):
        fixture = graph({"H": ["A", "B"], "A": [], "B": []})
        fixture["pages"]["A"]["foreign"] = True
        folder, data = self.run_cli(fixture, expected=2)
        self.assertEqual([r["item"] for r in self.receipts(folder) if r["op"] == "tap"], ["A", "B"])
        self.assertNotIn("A", [p["id"] for p in data["pages"]])
        self.assertIn("B", [p["id"] for p in data["pages"]])
        self.assertFalse(list(folder.rglob("*.xml")) + list(folder.rglob("*.png")))

    def test_display_inventory_does_not_invent_business_pass(self):
        fixture = graph({"H": ["H"]})
        fixture["pages"]["H"]["views"][0]["controls"][0]["kind"] = "display"
        folder, data = self.run_cli(fixture)
        self.assertEqual(data["coverage"][-1]["reason"], "display_only")
        self.assertEqual(data["business_rate"], "无可判定用例")
        self.assertFalse(any(r["op"] == "tap" for r in self.receipts(folder)))

    def test_actual_fifty_page_and_five_hundred_dispatch_limits(self):
        fixture = graph({"H": ["P" + str(i) for i in range(60)],
                         **{"P" + str(i): [] for i in range(60)}})
        _, data = self.run_cli(fixture, expected=2)
        self.assertEqual(len(data["pages"]), 50)
        self.assertTrue(any(c["reason"] == "page_limit" for c in data["frontier"]))
        fixture = graph({"H": [], **{"P" + str(i): [] for i in range(200)}})
        fixture["pages"]["H"] = dict(same_page_scroll=True, views=[
            {"controls": [edge("P" + str(i)) for i in range(100)]},
            {"controls": [edge("P" + str(i)) for i in range(100, 200)]}])
        _, data = self.run_cli(fixture, ["--max-pages", "300"], expected=2)
        self.assertEqual(data["operations"], 500)

    def test_rebuild_cli_no_device_or_source_mutation(self):
        folder, data = self.run_cli(graph({"H": []}))
        before = (folder / "journal.jsonl").read_bytes()
        output = self.folder / "rebuilt"
        result = subprocess.run([sys.executable, "-m", "workbench", "rebuild-ui", "--journal",
                                 str(folder / "journal.jsonl"), "--output", str(output)],
                                cwd=ROOT, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads((output / "ui-run.json").read_text()), data)
        self.assertEqual((folder / "journal.jsonl").read_bytes(), before)

    def test_sigint_retains_readable_partial_report(self):
        fixture = graph({"H": []}); fixture["faults"] = {"hang_request": 1}
        source = self.folder / "fixture.json"; source.write_text(json.dumps(fixture))
        out = self.folder / "interrupt"
        p = subprocess.Popen([sys.executable, "-m", "workbench", "run", "--package", "com.example.fixture",
                              "--strategy", "dfs-v1", "--ui-fixture", str(source), "--output", str(out)],
                             cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            until = time.monotonic() + 3
            while time.monotonic() < until:
                receipts = list(out.glob("*/fixture-receipts.jsonl"))
                if receipts and receipts[0].stat().st_size:
                    break
                time.sleep(0.01)
            self.assertTrue(receipts)
            p.send_signal(signal.SIGINT)
            stdout, stderr = p.communicate(timeout=3)
            self.assertEqual(p.returncode, 2, (stdout, stderr))
            [report] = out.glob("*/ui-run.json")
            data = json.loads(report.read_text())
            self.assertEqual(data["exit_code"], 2)
            self.assertEqual(data["dispatches"]["1"]["status"], "execution_unknown")
        finally:
            if p.poll() is None:
                p.kill(); p.communicate()

    def test_disk_intent_failure_stops_dispatch_and_terminates_worker(self):
        source = self.folder / "fixture.json"; source.write_text(json.dumps(graph({"H": []})))
        args = parser().parse_args(["run", "--package", "com.example.fixture", "--strategy", "dfs-v1",
                                    "--ui-fixture", str(source), "--output", str(self.folder / "out")])
        original = Journal.append
        def fault(journal, kind, **data):
            if kind == "intent":
                raise OSError("synthetic disk failure")
            return original(journal, kind, **data)
        with patch.object(Journal, "append", fault):
            code, folder = execute(args)
        self.assertEqual(code, 2)
        self.assertFalse(self.receipts(folder))
        self.assertEqual(rebuild(folder / "journal.jsonl")["health"], "quarantined")

    def test_default_read_only_task_config_and_unknown_keys(self):
        config = dict(schema="android-ui-task/1", task_id="fixture-navigation", strategy="dfs-v1",
                      package="com.example.fixture", start={"anchor": {"id": "com.example.fixture:id/home_title"}},
                      authorization_ref="APPROVED_FIXTURE_SCOPE", driver_profile_ref="APPROVED_DRIVER_PROFILE",
                      limits=dict(max_depth=4, max_pages=50, max_seconds=900, max_actions=500),
                      completion={"kind": "bounded_navigation_frontier_exhausted"})
        fixture = graph({"H": []})
        fixture["pages"]["H"]["anchors"] = ["com.example.fixture:id/home_title"]
        self.run_cli(fixture, config=config)
        bad = copy.deepcopy(config); bad["completion"]["kind"] = "business_success"
        self.run_cli(graph({"H": []}), expected=2, config=bad)

    def test_quarantined_transport_never_accepts_next_attempt(self):
        fixture = graph({"H": []}); fixture["faults"] = {"hang_request": 1}
        source = self.folder / "fixture.json"; source.write_text(json.dumps(fixture))
        journal = Journal(self.folder)
        transport = FixtureTransport(source, journal, 0.3, 500)
        try:
            with self.assertRaisesRegex(Halt, "execution_unknown"):
                transport.request("restart")
            count = transport.used
            with self.assertRaisesRegex(Halt, "device_quarantined"):
                transport.request("observe")
            self.assertEqual(transport.used, count)
        finally:
            transport.close()
            journal.close()
        self.assertEqual([r["op"] for r in self.receipts(self.folder)], ["restart"])
        self.assertIsNotNone(transport.process.poll())


if __name__ == "__main__":
    unittest.main()
