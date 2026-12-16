"""Synthetic B-01 archive only. No network, ADB or writes to old tasks."""
import base64
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench.blind.common import put, read, sha
from workbench.blind.engine import Engine, blank, seal
from workbench.blind.report import report
from workbench.blind.screen import interpret
from workbench.clone import baseline

PACKAGE = baseline._CONTRACT["target"]["package"]
ONE_PIXEL = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


class Fixture:
    graph = {"root": {"菜单": "A", "帮助": "root"}, "A": {"设置": "B", "详情": "C"},
             "B": {"首页": "D"}, "D": {"帮助": "E", "关于": "F"},
             "E": {"详情": "too deep"}, "C": {}, "F": {}}

    def __init__(self):
        self.history = ["root"]

    def observe(self, launching=False):
        state = self.history[-1]
        def button(text, extra=""):
            return (f'<node package="{PACKAGE}" class="Button" text="{text}" '
                    f'clickable="true" enabled="true" {extra}/>')
        content = f'<node package="{PACKAGE}" text="secret-{state}" />'
        content += "".join(button(k) for k in self.graph[state])
        if state == "root":
            content += "".join(button(f"购买 secret{i}") for i in range(12))
            content += "".join(button(f"secret{i}") for i in range(7))
            content += "".join(button(f"选项{i}", 'checkable="true"') for i in range(5))
            content += f'<node package="{PACKAGE}" class="ScrollView" scrollable="true" enabled="true"/>'
            content += f'<node package="{PACKAGE}" class="Unknown" scrollable="true" enabled="true"/>'
        elif state != "F":
            content += button("返回")
        xml = f"<hierarchy>{content}</hierarchy>"
        return interpret(xml, PACKAGE, PACKAGE), xml.encode(), ONE_PIXEL, PACKAGE

    def operate(self, action, current):
        if action == "launch":
            self.history = ["root"]
        elif action == "back":
            self.history = ["root"] if self.history[-1] == "C" else self.history[:-1]
        elif action["kind"] == "tap":
            dest = self.graph[self.history[-1]][action["label"]]
            if dest != self.history[-1]:
                self.history.append(dest)


class TestBaseline(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "secret-task"
        self.path.mkdir()
        target = dict(baseline._CONTRACT["target"], model="synthetic")
        run = blank()
        Engine(self.path, run, Fixture(), lambda: None).discover()
        plan = seal(self.path, run, target)
        Engine(self.path, run, Fixture(), lambda: None).replay(plan)
        run["sessions"] = [dict(alias=k, cleanup="confirmed") for k in ("secret-A", "secret-B")]
        put(self.path / "run.json", run)
        put(self.path / "inputs.json", {})
        task = dict(target=target, id="secret", status="completed", commit="fixture",
                    manifest={"build": "fixture"}, exit_code=0, cleanup="confirmed")
        report(self.path, task, run)
        put(self.path / "task.json", task)
        gaps = dict(baseline._BASE["unverified"], no_observable_change=[
            r["id"] for r in run["entries"] if r["entry"]["kind"] == "tap"
            and r["status"] == "unchanged"])
        verified = [r["id"] for r in run["entries"] if "replay" in r]
        self.assertEqual((len(run["frames"]), len(verified)), (44, 6))
        self.assertRaises(baseline.InvalidBaseline, baseline.load, self.path)
        pinned = patch.dict(baseline._BASE, commit="fixture", build="fixture",
                            sha256=task["artifacts"], verified=verified, unverified=gaps)
        pinned.start()
        self.addCleanup(pinned.stop)

    def test_raw_rows_and_sanitized_cli(self):
        rows = baseline.load(self.path)
        self.assertEqual(rows, [r for r in read(self.path / "run.json")["entries"]
                                if r["entry"]["kind"] == "tap"])
        self.assertEqual(len(rows), 32)
        std = StringIO()
        with redirect_stdout(std):
            self.assertEqual(baseline.main([str(self.path)]), 0)
        payload = std.getvalue()
        self.assertNotIn("secret", payload)
        self.assertNotIn(PACKAGE, payload)
        self.assertNotIn("购买", payload)
        data = json.loads(payload)
        self.assertEqual(len(data["uncovered"]), 26)
        self.assertEqual(data["counts"], dict(unsafe=12, unknown=7, inputs_or_mutations=5,
                                             depth_limit=1, no_observable_change=1))
        self.assertTrue(any(g["shape"]["source_count"] > 1 for g in data["uncovered"]))

    def test_write_once_outside_task(self):
        other = self.path.parent / "out.json"
        with redirect_stderr(StringIO()):
            args = [str(self.path), "--output"]
            self.assertEqual(baseline.main(args + [str(self.path / "new.json")]), 2)
            self.assertFalse((self.path / "new.json").exists())
            self.assertEqual(baseline.main(args + [str(other)]), 0)
            self.assertEqual(baseline.main(args + [str(other)]), 2)
            self.assertEqual(len(read(other)["uncovered"]), 26)

    def test_truncated_changed_extra_and_linked_files(self):
        for name in [*baseline._BASE["sha256"], "frame-0001.xml", "frame-0044.png"]:
            path = self.path / name
            original = path.read_bytes()
            path.chmod(0o600)
            path.write_bytes(original[:-1])
            self.assertRaises(baseline.InvalidBaseline, baseline.load, self.path)
            path.write_bytes(original)
        extra = self.path / "frame-0045.xml"
        extra.touch()
        self.assertRaises(baseline.InvalidBaseline, baseline.load, self.path)
        extra.unlink()
        png = self.path / "frame-0002.png"
        png.unlink()
        png.symlink_to(self.path / "frame-0001.png")
        self.assertRaises(baseline.InvalidBaseline, baseline.load, self.path)

    def test_cross_frame_and_session_confusion(self):
        run_path = self.path / "run.json"
        task = read(self.path / "task.json")
        for error in ("frame", "replay", "session", "count"):
            with self.subTest(error=error):
                run = read(run_path)
                if error == "frame":
                    run["events"][0]["before"] = "frame-0041"
                elif error == "replay":
                    next(r for r in run["entries"] if "replay" in r)["replay"]["proof"] = []
                elif error == "session":
                    run["sessions"][1]["alias"] = run["sessions"][0]["alias"]
                else:
                    run["entries"].pop(0)
                # Pin a deliberately inconsistent fixture to exercise cross-record checks.
                old = run_path.read_bytes()
                put(run_path, run)
                task["artifacts"]["run.json"] = sha(run_path.read_bytes())
                put(self.path / "task.json", task)
                with patch.dict(baseline._BASE, sha256=task["artifacts"]):
                    self.assertRaises(baseline.InvalidBaseline, baseline.load, self.path)
                run_path.write_bytes(old)

    def test_missing_data_no_private_error(self):
        err = StringIO()
        with redirect_stderr(err), redirect_stdout(StringIO()) as out:
            self.assertEqual(baseline.main([str(self.path / "secret-path")]), 2)
        self.assertNotIn("secret", err.getvalue())
        self.assertEqual(out.getvalue(), "")
