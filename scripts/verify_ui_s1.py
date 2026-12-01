"""Archive real offline CLI receipts with assertion-backed, synthetic-only evidence."""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    base = json.loads((ROOT / "examples/ui-five-level.json").read_text())
    cases = [
        ("four-level", {}, [], 0),
        ("depth-one", {}, ["--max-depth", "1"], 0),
        ("page-limit", {}, ["--max-pages", "1"], 2),
        ("action-limit", {}, ["--max-actions", "1"], 2),
        ("fsync-cutoff", {"cross_deadline_request": 1}, [], 2),
        ("queue-cutoff", {"queue_cross_request": 1}, [], 2),
        ("hung-worker", {"hang_request": 1, "hang_cleanup": True}, ["--max-seconds", "0.4"], 2),
        ("foreign-window", {"foreign_request": 1}, [], 2),
    ]
    summaries = []
    for name, faults, options, expected in cases:
        directory = args.output / name
        directory.mkdir()
        fixture = {**base, "faults": faults}
        input_path = directory / "fixture.json"
        input_path.write_text(json.dumps(fixture, sort_keys=True) + "\n")
        result = subprocess.run([sys.executable, "-m", "workbench", "run", "--package", "com.example.fixture",
                                 "--strategy", "dfs-v1", "--ui-fixture", str(input_path.resolve()),
                                 "--output", str((directory / "raw").resolve()), *options],
                                cwd=ROOT, capture_output=True, text=True, timeout=10)
        if result.returncode != expected:
            raise AssertionError(f"{name}: expected {expected}, actual {result.returncode}")
        [source] = (directory / "raw").glob("*/ui-run.json")
        report = json.loads(source.read_text())
        receipt_path = source.parent / "fixture-receipts.jsonl"
        receipts = [json.loads(line) for line in receipt_path.read_text().splitlines()] if receipt_path.exists() else []
        business = [r for r in receipts if r["op"] != "close"]
        if name in {"fsync-cutoff", "queue-cutoff"}:
            assert not business and report["dispatches"]["1"]["status"] == "not_sent_deadline"
            assert report["operations"] == 1
        if name == "hung-worker":
            assert [r["op"] for r in business] == ["restart"]
            assert report["health"] == "quarantined"
            assert report["dispatches"]["1"]["status"] == "execution_unknown"
        if name == "four-level":
            assert [p["id"] for p in report["pages"]] == ["H", "A", "B", "C", "S"]
            assert not any(r.get("edge") == "d" for r in receipts)
        if name == "depth-one":
            assert not any(r["op"] in {"tap", "scroll"} for r in business)
        if name == "foreign-window":
            assert not report["pages"]
            assert not list(source.parent.glob("*.png")) + list(source.parent.glob("*.xml"))
        copied = {}
        for filename in ("ui-run.json", "journal.jsonl", "checkpoint.json", "manifest.json", "fixture-receipts.jsonl"):
            original = source.parent / filename
            if original.exists():
                target = directory / filename
                shutil.copyfile(original, target)
                copied[filename] = hashlib.sha256(target.read_bytes()).hexdigest()
        rebuilt = directory / "rebuilt"
        replay = subprocess.run([sys.executable, "-m", "workbench", "rebuild-ui", "--journal",
                                 str((directory / "journal.jsonl").resolve()), "--output", str(rebuilt.resolve())],
                                cwd=ROOT, capture_output=True, timeout=5)
        assert replay.returncode == expected
        assert json.loads((rebuilt / "ui-run.json").read_text()) == report
        summaries.append(dict(case=name, evidence_kind="offline_fixture", exit_code=result.returncode,
                              rebuild_exit=replay.returncode, bottom_business_requests=len(business),
                              pages=len(report["pages"]), operations=report["operations"],
                              health=report["health"], hashes=copied))
        print(f"{name}: exit={result.returncode}, rebuild={replay.returncode}, bottom_requests={len(business)}")
    (args.output / "acceptance.json").write_text(json.dumps(dict(
        python=platform.python_version(), platform=platform.system(), cases=summaries,
        devices_tested=0, network_requests=0, s2_write_acceptance="not_run"), indent=2) + "\n")


if __name__ == "__main__":
    main()
