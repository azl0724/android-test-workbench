"""Synthetic counterexamples only. No device, real F inventory or exporter is used."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

PACKAGE = "com.pengyou.cloneapp"
PROBE = "dev.workbench.fixture.cloneprobe"
# The remaining F9xxx slots are deliberately synthetic, never claims about B-01.
BASELINE = ["F0002", "F0003", "F0007", "F0008", "F0017", "F0028", "F0033"] + [
    f"F{9000 + n}" for n in range(25)
]
NEW = "N" + sha256(b"synthetic|help|tap").hexdigest()[:16]


def png(pixel):
    """One distinct, decodable grayscale pixel per capture."""
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes([0, pixel])))
            + chunk(b"IEND", b""))


class SelectorCounterexamples(unittest.TestCase):
    def test_identical_text_does_not_merge_different_controls(self):
        from workbench.blind.screen import interpret
        from workbench.clone.explorer import inspect

        buttons = "".join(
            f'<node package="{PACKAGE}" resource-id="{PACKAGE}:id/{rid}" text="帮助" '
            'class="android.widget.Button" clickable="true" enabled="true" displayed="true"/>'
            for rid in ("help", "other_help")
        )
        xml = f"<hierarchy>{buttons}</hierarchy>"
        baseline = interpret(xml, PACKAGE, PACKAGE)
        view = inspect(xml, PACKAGE, PACKAGE)
        self.assertEqual(view["state"], baseline.state)
        taps = [entry for entry in view["entries"] if entry["kind"] == "tap"]
        self.assertEqual(len(taps), 2)
        self.assertEqual({t["key"]: t["selector"] for t in taps},
                         {t["key"]: t["selector"] for t in baseline.choices})
        self.assertEqual(len({t["id"] for t in taps}), 2)
        self.assertNotEqual(taps[0]["selector"], taps[1]["selector"])
        for entry in taps:
            source = f'{view["state"]}|{entry["key"]}|tap'.encode()
            self.assertEqual(entry["id"], "N" + sha256(source).hexdigest()[:16])

        # A repeated key on a different source page is a different feature.
        changed = xml.replace("<hierarchy>", f'<hierarchy><node package="{PACKAGE}" text="详情"/>')
        other = inspect(changed, PACKAGE, PACKAGE)
        original = {t["key"]: t["id"] for t in taps}
        repeated = {t["key"]: t["id"] for t in other["entries"] if t["kind"] == "tap"}
        self.assertEqual(original.keys(), repeated.keys())
        self.assertTrue(set(original.values()).isdisjoint(repeated.values()))


class CloneCounterexamples(unittest.TestCase):
    def put(self, name, value):
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
        (self.folder / name).write_bytes(raw)
        return sha256(raw).hexdigest()

    def proof(self, key=None, session=None):
        self.serial += 1
        name = f"frame-{self.serial:04d}"
        xml = (f'<hierarchy><node package="{PACKAGE}" text="{name}" '
               f'resource-id="{PACKAGE}:id/help" /></hierarchy>').encode()
        if key in ("L06", "L07", "L09", "L10"):
            marker = session["token"] if key in ("L07", "L10") else "EMPTY"
            instance = "L06" if key == "L07" else key
            pid = sha256((session["alias"] + instance).encode()).hexdigest()[:32]
            xml = (f'<hierarchy><node package="{PROBE}" class="android.widget.TextView" '
                   f'resource-id="{PROBE}:id/marker" text="{marker}" displayed="true"/>'
                   f'<node package="{PROBE}" class="android.widget.TextView" '
                   f'resource-id="{PROBE}:id/process_id" text="{pid}" displayed="true"/></hierarchy>').encode()
        image = png(self.serial)
        (self.folder / f"{name}.xml").write_bytes(xml)
        (self.folder / f"{name}.png").write_bytes(image)
        return dict(name=name, xml=sha256(xml).hexdigest(), png=sha256(image).hexdigest())

    def seal(self):
        plan = [{k: row[k] for k in ("id", "steps", "expected")} for row in self.rows.values()]
        self.evidence["plan_sha256"] = self.put("frozen.json", plan)

    def check(self, code):
        from workbench.clone.verify import verify

        self.put("cases.json", dict(version="clone-v1", target=PACKAGE, cases=list(self.rows.values()),
                                    coverage=self.coverage))
        self.put("sessions.json", self.sessions)
        self.put("evidence.json", self.evidence)
        self.assertEqual(verify(self.folder), code)

    def build_fixture(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.serial = 0
        self.sessions = [dict(alias=c * 18, token="ATW" + c * 16, cleanup="confirmed")
                         for c in ("a", "b")]
        self.evidence = dict(baseline_ids=BASELINE.copy(), bindings=[])
        self.rows = {}
        self.bindings = {}
        ids = BASELINE + [NEW] + [f"L{n:02d}" for n in range(1, 12)]
        for key in ids:
            run = key not in BASELINE[8:]
            self.rows[key] = dict(id=key, module="合成夹具", label="帮助", precondition="离线",
                                  steps=[f"{key} tap {PACKAGE}:id/help"], expected=f"{key} OK",
                                  runnable=run, status="verified" if run else "blocked",
                                  reason="" if run else "用途不明", first=None, replay=None)
        for phase, session in zip(("first", "replay"), self.sessions):
            for key, row in self.rows.items():
                if row["runnable"]:
                    event = dict(session=session["alias"], before=self.proof(), after=self.proof(key, session))
                    row[phase] = dict(**event, actual=row["expected"], passed=True)
                    # Separate copies ensure mutating a claim never silently edits its receipt.
                    binding = dict(id=key, **deepcopy(event))
                    self.bindings[key, phase] = binding
                    self.evidence["bindings"].append(binding)
        self.coverage = dict(known=33, executed=9, verified=9, failed=0, blocked=24,
                             baseline_known=32, baseline_executed=8, baseline_verified=8)
        self.seal()

    def setUp(self):
        self.build_fixture()
        # Every mutation starts with a verified control, even in an isolated test run.
        self.check(0)

    def test_alias_cannot_be_reused_even_with_matching_receipts(self):
        alias = self.sessions[1]["alias"] = self.sessions[0]["alias"]
        for key, row in self.rows.items():
            if row["replay"]:
                row["replay"]["session"] = self.bindings[key, "replay"]["session"] = alias
        self.check(2)

    def test_different_sessions_cannot_share_marker(self):
        self.sessions[1]["token"] = self.sessions[0]["token"]
        self.check(2)

    def test_cleanup_must_be_confirmed_in_both_rounds(self):
        for index in (0, 1):
            with self.subTest(round=index):
                self.sessions[index]["cleanup"] = "unknown"
                self.check(2)
            self.sessions[index]["cleanup"] = "confirmed"

    def test_single_session_is_incomplete(self):
        self.sessions.pop()
        self.check(2)

    def test_replay_cannot_belong_to_first_session(self):
        self.rows["L07"]["replay"]["session"] = self.sessions[0]["alias"]
        self.bindings["L07", "replay"]["session"] = self.sessions[0]["alias"]
        self.check(2)

    def test_same_label_different_selector_after_freeze(self):
        row = self.rows["F0002"]
        row["steps"][0] = row["steps"][0].replace(":id/help", ":id/other_help")
        self.check(2)

    def test_rewritten_plan_and_step_cannot_bypass_original_digest(self):
        self.rows["F0002"]["steps"] = ["tap another selector"]
        digest = self.evidence["plan_sha256"]
        self.seal()
        self.evidence["plan_sha256"] = digest
        self.check(2)

    def test_duplicate_binding_is_ambiguous(self):
        self.evidence["bindings"].append(deepcopy(self.bindings["L07", "first"]))
        self.check(2)

    def test_swapped_steps_have_valid_hashes_and_unique_filenames(self):
        write = self.rows["L07"]["replay"]
        isolate = self.rows["L09"]["replay"]
        for side in ("before", "after"):
            write[side], isolate[side] = isolate[side], write[side]
        self.check(2)

    def test_cross_round_swap_preserves_the_set_of_all_files(self):
        row = self.rows["L10"]
        first, replay = row["first"], row["replay"]
        first["after"], replay["after"] = replay["after"], first["after"]
        self.check(2)

    def replace_replay_capture(self, key, suffix, data):
        claim = self.rows[key]["replay"]["after"]
        receipt = self.bindings[key, "replay"]["after"]
        (self.folder / f'{claim["name"]}.{suffix}').write_bytes(data)
        claim[suffix] = receipt[suffix] = sha256(data).hexdigest()

    def test_first_round_write_copied_under_new_names_and_hashes(self):
        original = self.rows["L07"]["first"]["after"]["name"]
        for suffix in ("xml", "png"):
            data = (self.folder / f"{original}.{suffix}").read_bytes()
            self.replace_replay_capture("L07", suffix, data)
        self.check(2)

    def test_marker_must_be_visible_unique_and_owned_by_the_fixture(self):
        name = self.rows["L07"]["replay"]["after"]["name"]
        data = (self.folder / f"{name}.xml").read_bytes()
        for kind, invalid in (
            ("foreign package", data.replace(f'package="{PROBE}"'.encode(), b'package="org.example"', 1)),
            ("hidden", data.replace(b'displayed="true"', b'displayed="false"', 1)),
            ("duplicate", data.replace(b"</hierarchy>", data[len(b"<hierarchy>"):])),
        ):
            with self.subTest(kind=kind):
                self.replace_replay_capture("L07", "xml", invalid)
                self.check(2)

    def test_same_process_is_not_a_restart_even_when_marker_survives(self):
        name = self.rows["L07"]["replay"]["after"]["name"]
        self.replace_replay_capture("L10", "xml", (self.folder / f"{name}.xml").read_bytes())
        self.check(2)

    def test_original_must_not_contain_clone_marker(self):
        name = self.rows["L09"]["replay"]["after"]["name"]
        data = (self.folder / f"{name}.xml").read_bytes()
        self.replace_replay_capture("L09", "xml", data.replace(b"EMPTY", self.sessions[1]["token"].encode()))
        self.check(2)

    def test_backwards_capture_even_when_both_records_agree(self):
        for record in (self.rows["L04"]["replay"], self.bindings["L04", "replay"]):
            record["before"], record["after"] = record["after"], record["before"]
        self.check(2)

    def test_wrong_chain_order_even_with_resealed_plan(self):
        self.rows["L01"], self.rows["L11"] = self.rows["L11"], self.rows["L01"]
        self.seal()
        self.check(2)

    def test_reused_frame_even_when_receipt_agrees(self):
        row = self.rows["L07"]
        for source in ("first", "replay"):
            with self.subTest(source=source):
                frame = row[source]["before"]
                row["replay"]["after"] = self.bindings["L07", "replay"]["after"] = frame
                self.check(2)

    def test_unrelated_steps_cannot_reuse_an_endpoint(self):
        frame = self.rows["L01"]["first"]["after"]
        self.rows["L11"]["first"]["before"] = self.bindings["L11", "first"]["before"] = frame
        self.check(2)

    def test_adjacent_same_session_endpoint_can_be_shared(self):
        frame = self.rows["L07"]["first"]["after"]
        self.rows["L08"]["first"]["before"] = self.bindings["L08", "first"]["before"] = frame
        self.check(0)

    def test_missing_screenshot_or_altered_xml(self):
        frame = self.rows["L11"]["replay"]["after"]["name"]
        for suffix in ("png", "xml"):
            with self.subTest(suffix=suffix):
                path = self.folder / f"{frame}.{suffix}"
                raw = path.read_bytes()
                if suffix == "png":
                    path.unlink()
                else:
                    path.write_bytes(raw + b"\n")
                self.check(2)
            path.write_bytes(raw)

    def test_invalid_capture_even_with_updated_checksums(self):
        claim = self.rows["L10"]["replay"]["after"]
        receipt = self.bindings["L10", "replay"]["after"]
        for suffix, junk in (("xml", b"<hierarchy>"), ("png", b"not a screenshot")):
            with self.subTest(suffix=suffix):
                path = self.folder / f'{claim["name"]}.{suffix}'
                original = path.read_bytes()
                path.write_bytes(junk)
                claim[suffix] = receipt[suffix] = sha256(junk).hexdigest()
                self.check(2)
            path.write_bytes(original)
            claim[suffix] = receipt[suffix] = sha256(original).hexdigest()

    def test_chain_checks_never_inflate_entry_totals(self):
        for key in ("known", "verified", "executed"):
            self.coverage[key] += 11
        self.check(2)

    def test_historical_counts_cannot_replace_this_run(self):
        self.coverage.update(baseline_executed=7, baseline_verified=6)
        self.check(2)

    def test_seven_baseline_plus_one_new_is_still_too_few(self):
        key = BASELINE[7]
        self.rows[key].update(first=None, replay=None, status="blocked", reason="未执行", runnable=False)
        self.evidence["bindings"] = [b for b in self.evidence["bindings"] if b["id"] != key]
        self.coverage.update(executed=8, verified=8, blocked=25, baseline_executed=7, baseline_verified=7)
        self.check(2)

    def test_substituting_one_unexecuted_f_keeps_totals_but_breaks_inventory(self):
        self.rows[BASELINE[-1]]["id"] = "F9999"
        self.seal()
        self.check(2)

    def test_clean_sessions_do_not_replace_cleanup_assertion(self):
        self.rows.pop("L11")
        self.evidence["bindings"] = [b for b in self.evidence["bindings"] if b["id"] != "L11"]
        self.seal()
        self.check(2)

    def test_missing_replay_is_blocked_even_with_first_pass(self):
        self.rows["L10"].update(replay=None, status="blocked", reason="复测中断")
        self.evidence["bindings"].remove(self.bindings["L10", "replay"])
        self.check(2)

    def test_blocked_entry_needs_reason(self):
        self.rows[BASELINE[-1]]["reason"] = ""
        self.check(2)

    def test_explicit_failed_assertion_is_distinct_from_missing_evidence(self):
        row = self.rows["L09"]
        row.update(status="failed", reason="原应用出现本轮标记")
        row["replay"].update(passed=False, actual="原应用出现本轮标记")
        self.check(1)
