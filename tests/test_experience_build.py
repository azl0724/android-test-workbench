"""The redacted distribution is reproducible and cannot alter the device archive."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree
from zipfile import ZipFile

from workbench.experience import __main__ as app


class PreviewBuild(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_reproducible_distribution(self):
        one, two = self.root / "one", self.root / "two"
        meta = app.build(one)
        self.assertEqual(meta["local_pairs"], 0)
        self.assertEqual(meta["historical"], 32)
        self.assertEqual(meta["historical_verified"], 6)
        self.assertEqual(meta, app.build(two))
        for path in one.rglob("*"):
            if path.is_file():
                self.assertEqual(path.read_bytes(), (two / path.relative_to(one)).read_bytes())
        self.assertEqual(len(list(one.iterdir())), 6)
        raw = (one / "report.html").read_text(encoding="utf-8")
        embedded = json.loads(raw.split('id="data">', 1)[1].split("</script>", 1)[0])
        self.assertIsNone(embedded["current"])
        self.assertFalse(embedded["local_only"])
        trial = app.report.verify_exports(one / "preflight")
        self.assertEqual(embedded["preflight"], trial)
        self.assertEqual(len(trial["cases"]), 43)
        self.assertEqual(trial["coverage"]["executed"], 0)
        self.assertEqual(trial["coverage"]["blocked"], 32)
        self.assertTrue(all(not r["runnable"] and not r["first"] and not r["replay"] for r in trial["cases"]))
        self.assertEqual({r["id"] for r in trial["cases"]}, app.report.CHAIN | {r["id"] for r in embedded["entries"]})
        history = json.loads((one / "history.json").read_bytes())
        self.assertEqual(embedded["entries"], history["entries"])
        review = embedded["review"]
        self.assertEqual(set(review), {r['id'] for r in history['entries'] if not r['verified']})
        self.assertEqual(len(review), 26)
        self.assertTrue(all(status in app.report.STATUS and note.strip()
                            for status, note in review.values()))
        self.assertEqual(review["F0005"][0], "verified")
        self.assertEqual(review["F0014"][0], "blocked")
        self.assertEqual(sum(c["executed"] for c in history["entries"]), 7)
        self.assertEqual(len([c for c in history["entries"] if not c["verified"]]), 26)
        self.assertEqual([c["id"] for c in history["entries"] if c["verified"]], app.BASE["verified"])
        for line in (one / "SHA256SUMS.txt").read_text().splitlines():
            digest, file = line.split("  ")
            self.assertEqual(digest, hashlib.sha256((one / file).read_bytes()).hexdigest())
        summary = json.loads((one / "review.json").read_bytes())
        self.assertEqual(summary, embedded['summary'])
        self.assertEqual(summary["version"], "clone-review-v1")
        self.assertNotIn("coverage", summary)
        self.assertEqual(len(summary['cases']), 43)
        self.assertEqual({c["id"] for c in summary['cases']}, {c["id"] for c in trial['cases']})
        self.assertIn("旧", summary["incident"] + summary["title"])
        for item in summary["cases"]:
            self.assertTrue(item["evidence"] and item["steps"] and item["expected"])
            self.assertNotIn("预检受阻", item["module"])
            if item['id'].startswith('L') and int(item['id'][1:]) >= 7:
                self.assertIn('非空即停止写入', item['steps'][6])
            if item['id'] == 'L07':
                self.assertIn('断言失败', item['evidence'])
                self.assertIn('复核退出 1', item['evidence'])
            if item['id'].startswith('F') and item['status'] == 'verified':
                self.assertIn('仅核对目标页面', item['expected'])
                self.assertEqual(item['expected'], item['steps'][-1])
            if item["id"] in review:
                self.assertEqual([item["status"], item["actual"]], review[item["id"]])
        with ZipFile(one / "features.xlsx") as book:
            xml = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml"))
            ids = [r[0].findtext(".//{*}t") for r in xml.findall(".//{*}row")]
            self.assertEqual(ids[1:], [row["id"] for row in summary["cases"]])
            for line, item in zip(xml.findall(".//{*}row")[1:], summary["cases"], strict=True):
                self.assertEqual(line[8].findtext(".//{*}t"),app.report.STATUS[item["status"]])
                self.assertEqual(line[7].findtext(".//{*}t"),item["evidence"])
            self.assertFalse(xml.findall(".//{*}f"))
            self.assertFalse(xml.findall(".//{*}hyperlink"))

    def test_refuse_existing_or_private_output(self):
        out = self.root / "existing"
        out.mkdir()
        with self.assertRaises(FileExistsError):
            app.build(out)
        with self.assertRaises(RuntimeError):
            app.build(out / "new", self.root)
        self.assertFalse(list(out.iterdir()))

    def test_reject_incomplete_and_inconsistent_indexes(self):
        for key, field, invalid in (("F0005", 2, 3), ("F0005", 5, [45]),
                                    ("F0003", 6, []), ("F0007", 4, "unknown"),
                                    ("F0001", 3, "../../private")):
            with self.subTest(id=key):
                index = app.read(app.HERE / "index.json")
                index[key][field] = invalid
                with self.assertRaises(RuntimeError):
                    app.entries(index)
