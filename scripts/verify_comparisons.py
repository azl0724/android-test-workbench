"""Run the actual offline CLI against immutable archives and keep CI artifacts."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "docs/acceptance/reader"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    paths = [ARCHIVE / name / "report.json" for name in ("buggy", "fixed-shelf", "fixed-help", "crash-repeat")]
    before = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    for name, code, outcome, failures in (("fixed-shelf", 0, "passed", 0),
                                         ("fixed-help", 0, "not_observed", 0),
                                         ("crash-repeat", 1, "reproduced", 2)):
        output = args.output.resolve() / name
        result = subprocess.run([sys.executable, "-m", "workbench", "compare", "--baseline", str(paths[0]),
                                 "--current", str(ARCHIVE / name / "report.json"), "--output", str(output)],
                                cwd=ROOT, capture_output=True, text=True, timeout=30)
        if result.returncode != code:
            raise RuntimeError(f"{name}: expected exit {code}, got {result.returncode}: {result.stdout} {result.stderr}")
        data = json.loads((output / "comparison.json").read_text())
        expected = dict(total=2, valid=2, failures=failures)
        if (data["exit_code"] != code or data["outcome"] != outcome or not data["complete"]
                or data["counts"] != expected or len(data["issues"]) != 2
                or sum(i["outcome"] == "not_retested" for i in data["issues"]) != 1):
            raise RuntimeError(f"{name}: comparison content mismatch")
        text = (output / "comparison.md").read_text()
        if f"总尝试 2 / 有效 2 / 失败 {failures}" not in text or "本轮未复测" not in text:
            raise RuntimeError(f"{name}: Markdown content mismatch")
        print(f"{name}: exit={result.returncode}, outcome={outcome}, total=2 valid=2 failures={failures}, not_retested=1")
    after = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    if before != after:
        raise RuntimeError("Archive inputs changed")
    print("All archive input SHA-256 values unchanged.")


if __name__ == "__main__":
    main()
