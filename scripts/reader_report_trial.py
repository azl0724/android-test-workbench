"""Offline 0.1 report trial. Use a fresh output directory; never call a device."""
import argparse
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from workbench.business_html import evidence_open_supported


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.links.append(unquote(dict(attrs)["href"]))


def trial(out):
    out = Path(out).resolve()
    out.mkdir(exist_ok=False)
    empty = out / "empty-path"
    empty.mkdir()

    def cli(*args, code=0):
        proc = subprocess.run([sys.executable, "-m", "workbench", *args], cwd=ROOT,
                              env={**os.environ, "PATH": str(empty)}, capture_output=True,
                              encoding="utf-8", timeout=30)
        if proc.returncode != code:
            raise ValueError((proc.returncode, proc.stdout, proc.stderr))

    for name, expected in [("buggy", "通过 0 次，失败 2 次"), ("fixed-shelf", "通过 2 次，失败 0 次")]:
        source = ROOT / "docs/acceptance/reader" / name
        folder = out / name
        shutil.copytree(source, folder)
        archive = folder / "report.json"
        cli("report", archive)
        html = (folder / "report.html").read_text(encoding="utf-8")
        assert expected in html and "无可判定用例" in html
        assert archive.read_bytes() == (source / "report.json").read_bytes()
        links = Links()
        links.feed(html)
        if name == "buggy":
            if evidence_open_supported():
                assert len(set(links.links)) == 2
            else:
                assert not links.links and "platform_safe_evidence_open_unavailable" in html
        for link in links.links:
            assert (folder / link).read_bytes() == (source / link).read_bytes()
        cli("report", archive, code=2)
        assert (folder / "report.html").read_text(encoding="utf-8") == html
        print(name, expected, "reachable PNGs:", len(set(links.links)))
    missing = out / "without-evidence"
    missing.mkdir()
    shutil.copyfile(out / "buggy/report.json", missing / "report.json")
    cli("report", missing / "report.json")
    html = (missing / "report.html").read_text(encoding="utf-8")
    links = Links()
    links.feed(html)
    reason = ("missing_or_unsafe_evidence" if evidence_open_supported()
              else "platform_safe_evidence_open_unavailable")
    assert not links.links and reason in html
    cli("run", "--package", "dev.workbench.fixture.reader", "--html-report",
        "--output", out / "startup", code=2)
    report, = (out / "startup").glob("*/report.json")
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["exit_code"] == 2 and data["startup_failure_stage"] == "device_context_entry"
    assert data["validation"]["coverage"] == [] and data["exploration"]["pages"] == []
    html = report.with_suffix(".html").read_text(encoding="utf-8")
    assert "driver_lifecycle_unverified" in html and "用户动作 0，业务断言 0" in html and "无可判定用例" in html
    print("missing evidence: no links; unadmitted driver: exit 2;", report.with_suffix(".html"))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    os.environ["PYTHONIOENCODING"] = "utf-8"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output")
    trial(parser.parse_args().output)
