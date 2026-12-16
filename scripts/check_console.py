"""Smoke-test the shipped archive from outside the checkout, without a device."""
from hashlib import sha256
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import selectors
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from package_console import APK, ARCHIVE, NAME, ROOT, git


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.ready = self.steps = False
        self.rows = 0

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        self.ids.add(attributes.get("id"))
        if tag == "body":
            self.ready = attributes.get("data-ready") == "true"
        if tag == "tbody":
            self.steps = attributes.get("id") == "steps"
        if tag == "tr" and self.steps:
            self.rows += 1

    def handle_endtag(self, tag):
        if tag == "tbody":
            self.steps = False


def check_page(tmp):
    url = "http://127.0.0.1:18765/"
    with urlopen(url + "api/tasks", timeout=5) as response:
        if json.load(response)["tasks"] != []:
            raise SystemExit("Expected an empty task list")
    result = subprocess.check_output([
        "google-chrome", "--headless", "--no-sandbox", "--disable-gpu",
        "--no-first-run", "--disable-background-networking", "--disable-sync",
        f"--user-data-dir={tmp}/chrome", "--virtual-time-budget=3000",
        "--dump-dom", url,
    ], timeout=45)
    page = Page()
    page.feed(result.decode())
    required = {"consent", "start", "history", "steps", "detail", "retry"}
    if not page.ready or page.rows != 11 or not required <= page.ids:
        raise SystemExit(f"Console ready={page.ready}, steps={page.rows}, missing={required - page.ids}")
    print("Chrome rendered the empty queue and 11 steps")


def smoke(tmp):
    subprocess.run(["unzip", "-q", ARCHIVE, "-d", tmp], check=True)
    app = tmp / NAME
    launcher = app / "Start.command"
    if not os.access(launcher, os.X_OK):
        raise SystemExit("Launcher lost its executable bit")
    subprocess.run(["bash", "-n", launcher], check=True)
    if (app / "SOURCE_COMMIT").read_text().strip() != git("rev-parse", "HEAD"):
        raise SystemExit("Source mismatch")
    digest = sha256((app / APK).read_bytes()).hexdigest()
    sidecar = (app / (APK + ".sha256")).read_text()
    if sidecar != digest + "\n" or digest != sha256((ROOT / APK).read_bytes()).hexdigest():
        raise SystemExit("Fixture mismatch")

    root = tmp / "empty workbench"
    root.mkdir()
    (root / "device.lock").touch()
    env = {"HOME": str(tmp), "PATH": str(tmp), "LANG": "C.UTF-8"}
    # Only Python on PATH. Never run adb or use a developer's existing workbench.
    (tmp / "python3").symlink_to(sys.executable)
    subprocess.run(["python3", "-B", "-c", "from workbench.clone.queue import build; print(build())"],
                   cwd=app, env=env, check=True, timeout=15)
    with subprocess.Popen([
        "python3", "-B", "-m", "workbench", "console", "--root", str(root),
        "--no-open", "--port", "18765",
    ], cwd=app, env=env, stdout=subprocess.PIPE) as server:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(server.stdout, selectors.EVENT_READ)
                if not selector.select(15) or server.stdout.readline().strip() != b"http://127.0.0.1:18765/":
                    raise SystemExit("Packaged server did not announce its loopback URL")
            check_page(tmp)
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        smoke(Path(directory))
