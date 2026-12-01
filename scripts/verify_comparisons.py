"""Run the actual offline CLI against immutable archives and keep CI artifacts."""
import argparse
import hashlib
import json
import re
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "docs/acceptance/reader"


def verify_issue_labels(text, expected):
    """Parse only the archive report's issue rows, independently of its renderer."""
    heading, following = "## 旧问题范围\n", "## 判定与逐次证据\n"
    if text.count(heading) != 1 or text.count(following) != 1:
        raise RuntimeError("Markdown issue section missing or duplicated")
    section = text.split(heading, 1)[1].split(following, 1)[0]
    rows = [line for line in section.splitlines() if line.strip()]
    actual = {}
    for line in rows:
        match = re.fullmatch(r"- ` ([^`]+) ` · .+ · ` ([^`]+) `", line)
        if not match or match[1] in actual:
            raise RuntimeError("Markdown issue row malformed or duplicated")
        actual[match[1]] = match[2]
    if actual != expected:
        raise RuntimeError(f"Markdown issue ID/label mismatch: expected {expected}, got {actual}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    paths = [ARCHIVE / name / "report.json" for name in ("buggy", "fixed-shelf", "fixed-help", "crash-repeat")]
    before = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    old_ids = [issue["id"] for issue in json.loads(paths[0].read_text())["issues"]]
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
        target = json.loads((ARCHIVE / name / "report.json").read_text())["baseline"]["issue"]
        label = {"passed": "同规则本轮验证通过", "not_observed": "本轮未观察到原异常",
                 "reproduced": "本轮仍复现"}[outcome]
        verify_issue_labels(text, {issue_id: label if issue_id == target else "本轮未复测"
                                   for issue_id in old_ids})
        if f"总尝试 2 / 有效 2 / 失败 {failures}" not in text or "本轮未复测" not in text:
            raise RuntimeError(f"{name}: Markdown content mismatch")
        print(f"{name}: exit={result.returncode}, outcome={outcome}, total=2 valid=2 failures={failures}, not_retested=1")
    after = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    if before != after:
        raise RuntimeError("Archive inputs changed")
    print("All archive input SHA-256 values unchanged.")


if __name__ == "__main__":
    main()
