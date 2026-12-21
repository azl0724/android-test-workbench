"""Home inventory interruption through real CLI execution and fixture worker."""
import json
import signal
import unittest
from unittest.mock import patch
import test_ui_s1 as helpers
from workbench.cli import parser
from workbench.ui_run import execute_ui
from workbench.ui_journal import Journal, rebuild


class PageAtomicTests(unittest.TestCase):
    setUp = helpers.S1Tests.setUp
    receipts = helpers.S1Tests.receipts

    def interrupted(self, position):
        graph = helpers.graph({"H":["A"], "A":[]})
        graph["pages"]["H"]["views"][0]["controls"] = [helpers.edge("A", id="open")]
        fixture = self.folder / "fixture.json"; fixture.write_text(json.dumps(graph))
        args = parser().parse_args(["run","--strategy","dfs-v1","--package","com.example.fixture",
                                   "--ui-fixture",str(fixture),"--output",str(self.folder/"out")])
        append = Journal.append; fired = []
        def interrupt(journal, kind, **data):
            append(journal, kind, **data)
            if not fired and (position == "page" and kind == "page" and data.get("id") == "H" or
                    position == "inventory" and kind == "coverage" and data.get("control") == "open"):
                fired.append(True); signal.raise_signal(signal.SIGINT)
        with patch.object(Journal,"append",interrupt):
            code, folder = execute_ui(args)
        self.assertEqual(fired,[True]); self.assertEqual(code,2)
        report = json.loads((folder/"ui-run.json").read_text())
        self.assertEqual(report,rebuild(folder/"journal.jsonl"))
        self.assertTrue(any(row.get("control") == "open" for row in report["frontier"]))
        self.assertFalse(any(row["op"] == "tap" for row in self.receipts(folder)))

    def test_sigint_after_first_page_retains_open(self): self.interrupted("page")
    def test_sigint_after_first_inventory_retains_open(self): self.interrupted("inventory")
