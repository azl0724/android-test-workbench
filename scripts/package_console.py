"""Package a clean checkout and the locally built disposable APK."""
from hashlib import sha256
import json
from pathlib import Path
import stat
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
APK = "fixtures/clone_probe/clone-probe.apk"
DOCS = ("docs/workbench-console.md", "docs/workbench-exploration.md")
CAPTURE_LOG = "scripts/capture_log.js"
EVIDENCE = ("workbench/clone/idle_evidence.py", "workbench/clone/launch_evidence.py")
VERSION = "0.3.0-preview.20"
NAME = f"workbench-console-{VERSION}"
ARCHIVE = ROOT / "dist" / f"{NAME}.zip"
LAUNCHER = """#!/bin/bash
set -eu
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/Library/Android/sdk/platform-tools:$PATH"
unset PYTHONPATH PYTHONHOME
if ! python3 -B -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    echo "请安装 Python 3.11 或更高版本，并确保 python3 指向它。" >&2
    exit 2
fi
root="${AT01_ROOT:-}"
if [ -z "$root" ]; then
    root="$(/usr/bin/osascript -e 'POSIX path of (choose folder with prompt "选择已有的工作台根目录（包含 device.lock）")')"
fi
if [ ! -f "$root/device.lock" ] || [ -L "$root/device.lock" ]; then
    echo "找不到原有工作台的 device.lock，请重新选择目录。" >&2
    exit 2
fi
echo "真机运行需要 adb 和本机 Appium（127.0.0.1:4723）。使用期间请保留此窗口。"
exec python3 -B -m workbench console --deepseek --root "$root"
"""


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT).decode().strip("\n")


def sources():
    # Never walk a local workbench directory for inputs. Only tracked runtime files.
    git("diff", "--exit-code", "HEAD", "--", "workbench", *DOCS, CAPTURE_LOG, "fixtures/clone_probe")
    for name in git("ls-files", "-z", "--", "workbench", *DOCS, CAPTURE_LOG).split("\0"):
        path = ROOT / name
        if not name or "__pycache__" in path.parts:
            continue
        if name in DOCS or path.suffix in {".py", ".json", ".html", ".css", ".js"}:
            if path.is_symlink() or path.resolve() != path:
                raise SystemExit(f"Unexpected link: {name}")
            yield name


def main():
    commit = git("rev-parse", "HEAD")
    files = sorted(sources())
    if CAPTURE_LOG not in files:
        raise SystemExit("Missing device capture log filter")
    if not set(EVIDENCE).issubset(files):
        raise SystemExit("Missing historical handoff verifier")
    contract = json.loads((ROOT / "workbench/clone/contract.json").read_bytes())
    if contract["operator"]["version"] != VERSION:
        raise SystemExit("Console version does not match the contract")
    if (ROOT / APK).resolve() != ROOT / APK:
        raise SystemExit("Expected a regular APK")
    apk = (ROOT / APK).read_bytes()
    digest = sha256(apk).hexdigest()
    ARCHIVE.parent.mkdir(exist_ok=True)
    with ZipFile(ARCHIVE, "w", compression=ZIP_DEFLATED) as bundle:
        def add(name, content, mode=0o644):
            entry = ZipInfo(f"{NAME}/{name}")
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | mode) << 16
            bundle.writestr(entry, content, compress_type=ZIP_DEFLATED)

        for name in files:
            add(name, (ROOT / name).read_bytes())
        add("Start.command", LAUNCHER, 0o755)
        add("SOURCE_COMMIT", commit + "\n")
        add(APK, apk)
        add(APK + ".sha256", digest + "\n")
    print(f"Source {commit}")
    print(f"{digest}  {APK}")
    print(f"{sha256(ARCHIVE.read_bytes()).hexdigest()}  {ARCHIVE.name}")


if __name__ == "__main__":
    main()
