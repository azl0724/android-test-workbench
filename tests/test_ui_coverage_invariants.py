"""Coverage facts survive revisits and require matched observation provenance."""
import hashlib
import json
import subprocess
import sys
import unittest

import test_ui_s1 as helpers
from workbench.ui_journal import rebuild


class CoverageInvariantTests(unittest.TestCase):
    setUp = helpers.S1Tests.setUp
    run_cli = helpers.S1Tests.run_cli
    receipts = helpers.S1Tests.receipts

    def rewrite(self, folder, mutate):
        path = folder / "journal.jsonl"
        lines = path.read_bytes().splitlines(keepends=True)
        rows = [json.loads(s) for s in lines]
        mutate(rows)
        for i, row in enumerate(rows, 1): row["event_seq"] = i
        path.write_bytes(lines[0] + b"".join((json.dumps(r)+"\n").encode() for r in rows[1:]))
        (folder / "checkpoint.json").write_text(json.dumps(dict(event_seq=1, offset=len(lines[0]),
            prefix_sha256=hashlib.sha256(lines[0]).hexdigest())))
        result = rebuild(path)
        output = folder / "rebuilt"
        proc = subprocess.run([sys.executable, "-m", "workbench", "rebuild-ui", "--journal", str(path),
                               "--output", str(output)], capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, result["exit_code"], proc.stderr)
        self.assertEqual(json.loads((output / "ui-run.json").read_text()), result)
        return result

    def two_views(self):
        fixture = helpers.graph({"H": []})
        fixture["pages"]["H"].update(same_page_scroll=True, views=[{"controls": []}, {"controls": []}])
        return fixture

    def test_duplicate_page_cannot_clear_unobserved_viewport(self):
        folder, _ = self.run_cli(self.two_views(), extra=["--max-actions", "1"], expected=2)
        def mutate(rows):
            page = json.loads(json.dumps(next(r for r in rows if r["kind"] == "page")))
            page["data"]["viewport"] = 1
            rows.insert(-1, dict(kind="coverage", data=dict(status="failed", reason="prior_failure")))
            rows.insert(-1, page)
        r = self.rewrite(folder, mutate)
        self.assertEqual((r["exit_code"], r["failures"], len(r["pages"])), (2, 1, 1))
        self.assertTrue(any(c.get("page") == "H" and c.get("viewport") == 1 for c in r["frontier"]))
        self.assertIn("journal_damaged", [e["reason"] for e in r["errors"]])
        self.assertEqual([x["op"] for x in self.receipts(folder)], ["restart", "close"])

    def test_revisit_preserves_confirmed_viewport(self):
        fixture = helpers.graph({"H": ["P", "Q"], "P": [], "Q": ["P"]})
        fixture["pages"]["P"].update(same_page_scroll=True, views=[{"controls": []}, {"controls": []}])
        folder, r = self.run_cli(fixture, extra=["--max-actions", "9"], expected=2)
        self.assertTrue(any(x["op"] == "scroll" and x["dispatch_id"] == "4" for x in self.receipts(folder)))
        self.assertFalse(any(c.get("page") == "P" and c.get("viewport") == 1 and
                             c.get("control") == "__viewport__" for c in r["frontier"]))

    def test_conflicting_navigation_actual_target_is_not_success(self):
        fixture = helpers.graph({"H": ["A"], "A": [], "B": []})
        fixture["pages"]["H"].update(same_page_scroll=True,
            views=[{"controls": [helpers.edge("A")]}, {"controls": [helpers.edge("B")]}])
        folder, _ = self.run_cli(fixture)
        def mutate(rows):
            row = next(r for r in rows if r["kind"] == "coverage" and
                       r["data"].get("reason") == "navigation_reached" and r["data"]["target"] == "B")
            self.assertEqual(row["data"]["dispatch_id"], "7")
            row["data"]["actual_target"] = "W"
        r = self.rewrite(folder, mutate)
        self.assertEqual(r["exit_code"], 2)
        self.assertFalse(any(c.get("reason") == "navigation_reached" and c.get("actual_target") == "W"
                             for c in r["coverage"]))

    def test_page_provenance_missing_or_misbound(self):
        for field, value in (("dispatch_id", None), ("dispatch_id", "3"), ("id", "W"),
                             ("viewport", 9), ("viewport", None)):
            with self.subTest(field=field):
                folder, _ = self.run_cli(self.two_views())
                def mutate(rows):
                    page = json.loads(json.dumps(next(r for r in rows if r["kind"] == "page")))
                    if value is None: page["data"].pop(field, None)
                    else: page["data"][field] = value
                    rows.insert(-1, dict(kind="coverage", data=dict(status="failed", reason="prior_failure")))
                    rows.insert(-1, page)
                r = self.rewrite(folder, mutate)
                self.assertEqual((r["exit_code"], r["failures"], len(r["pages"])), (2, 1, 1))

    def test_viewport_confirmation_cannot_change_reason_to_skip_checks(self):
        folder, _ = self.run_cli(self.two_views(), extra=["--max-actions", "1"], expected=2)
        def mutate(rows):
            rows.insert(-1, dict(kind="coverage", data=dict(page="H", viewport=1, control="__viewport__",
                item="__viewport__", dispatch_id="1", status="observed", reason="inventory")))
        r = self.rewrite(folder, mutate)
        self.assertIn("journal_damaged", [e["reason"] for e in r["errors"]])
        self.assertTrue(any(c.get("viewport") == 1 for c in r["frontier"]))

    def test_click_and_known_expansion_destination_conflicts(self):
        for reason in ("click_completed", "known_expansion"):
            with self.subTest(reason=reason):
                folder, _ = self.run_cli(helpers.graph({"H": ["A"], "A": []}))
                def mutate(rows):
                    row = json.loads(json.dumps(next(r for r in rows if r["kind"] == "coverage" and
                        r["data"].get("reason") == "navigation_reached")))
                    row["data"].update(reason=reason, actual_target="W")
                    rows.insert(-1, row)
                r = self.rewrite(folder, mutate)
                self.assertEqual(r["exit_code"], 2)
                self.assertIn("journal_damaged", [e["reason"] for e in r["errors"]])

    def test_success_destination_field_required(self):
        folder, _ = self.run_cli(helpers.graph({"H": ["A"], "A": []}))
        def mutate(rows):
            next(r for r in rows if r["kind"] == "coverage" and
                 r["data"].get("reason") == "navigation_reached")["data"].pop("actual_target", None)
        self.assertEqual(self.rewrite(folder, mutate)["exit_code"], 2)

    def test_authentic_page_and_navigation_positive(self):
        folder, r = self.run_cli(helpers.graph({"H": ["A"], "A": []}))
        for p in r["pages"]:
            terminal = r["dispatches"][p["dispatch_id"]]["terminal"]
            self.assertEqual((terminal["observation"]["page"], terminal["observation"]["viewport"]),
                             (p["id"], p["viewport"]))
        for c in r["coverage"]:
            if c.get("reason") == "navigation_reached": self.assertEqual(c["actual_target"], c["target"])
