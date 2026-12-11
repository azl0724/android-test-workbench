"""Launch Android Settings or an installed app and check its visible labels."""

import argparse
from http.client import HTTPConnection
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from urllib.error import HTTPError, URLError
from urllib.request import HTTPHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener


def adb(*args):
    result = subprocess.run(
        ["adb", *args], capture_output=True, timeout=30, encoding="utf-8", errors="replace"
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip() or "ADB failed")
    return result.stdout.strip()


class DeviceSelectionError(RuntimeError):
    def __init__(self, state):
        self.reason = state if state in ('offline', 'unauthorized') else ('absent' if state is None else 'not_ready')
        super().__init__('设备选择阶段: ' + self.reason)


def pick_device(listing, requested):
    devices = {}
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) >= 2 and not line.startswith(("List of devices", "*")):
            devices[fields[0]] = fields[1]
    if requested:
        if devices.get(requested) != "device":
            raise DeviceSelectionError(devices.get(requested))
        return requested
    ready = [serial for serial, state in devices.items() if state == "device"]
    if len(ready) != 1:
        raise RuntimeError(f"Expected one ready device; found {len(ready)}. "
                           "Check adb devices -l or set ANDROID_SERIAL.")
    return ready[0]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ConnectRefusedBeforeSend(RuntimeError):
    """Only produced at TCP connect, never for a lost HTTP response."""


class _LoopbackConnection(HTTPConnection):
    def connect(self):
        try:
            super().connect()
        except ConnectionRefusedError as exc:
            raise ConnectRefusedBeforeSend("loopback_connect_refused_before_send") from exc


class _LoopbackHandler(HTTPHandler):
    def http_open(self, request):
        return self.do_open(_LoopbackConnection, request)


class DeleteHTTPUnconfirmed(RuntimeError):
    pass


def api(method, path, body=None, *, port=4723):
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Invalid local Appium port")
    data = None if body is None else json.dumps(body).encode()
    request = Request(f"http://127.0.0.1:{port}" + path, data=data, method=method,
                      headers={"Content-Type": "application/json"})
    try:
        with build_opener(ProxyHandler({}), _NoRedirect(), _LoopbackHandler()).open(request, timeout=120) as response:
            if method == "DELETE" and response.status != 200:
                raise DeleteHTTPUnconfirmed(f"delete_http_{response.status}")
            return json.load(response)["value"]
    except HTTPError as exc:
        raise RuntimeError(f"{method} {path}: {exc.read().decode(errors='replace')}") from exc


def readable(xml, package, expected_text=None):
    for node in ET.fromstring(xml).iter():
        if node.get("package") != package or node.get("displayed") == "false":
            continue
        labels = [node.get(key, "") for key in ("text", "content-desc")]
        if expected_text is None:
            if any(label.strip() for label in labels):
                return True
        elif expected_text in labels:
            return True
    return False


def smoke(package=None, expected_text=None):
    if package is not None and not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)*", package):
        raise ValueError("Invalid Android package name")
    if expected_text is not None and not expected_text.strip():
        raise ValueError("Expected text cannot be empty")

    serial = pick_device(adb("devices", "-l"), os.environ.get("ANDROID_SERIAL"))
    launcher = "android.intent.category.LAUNCHER"
    if package is None:
        action = "android.settings.SETTINGS"
        intent = ["-a", action]
    else:
        action = "android.intent.action.MAIN"
        intent = ["-a", action, "-c", launcher, "-p", package]

    output = adb("-s", serial, "shell", "cmd", "package", "resolve-activity",
                 "--brief", *intent)
    component = re.search(r"(?m)^([\w.]+)/([\w.$]+)\s*$", output)
    if not component:
        raise RuntimeError(f"Could not resolve launcher for {package or 'Settings'}: {output}")

    resolved_package, activity = component.groups()
    launch = {"component": f"{resolved_package}/{activity}", "action": action, "wait": True}
    if package is not None:
        if resolved_package != package:
            raise RuntimeError(f"Expected launcher for {package}, got {resolved_package}")
        launch["categories"] = [launcher]
    package = resolved_package
    caps = {
        "platformName": "Android", "appium:automationName": "UiAutomator2",
        "appium:udid": serial, "appium:noReset": True, "appium:autoLaunch": False,
        "appium:appPackage": package, "appium:appActivity": activity,
    }
    session = api("POST", "/session", {"capabilities": {"alwaysMatch": caps}})
    path = "/session/" + session["sessionId"]
    try:
        api("POST", path + "/execute/sync", {"script": "mobile: startActivity",
            "args": [launch]})
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if readable(api("GET", path + "/source"), package, expected_text):
                break
            time.sleep(0.5)
        else:
            label = "a visible label" if expected_text is None else repr(expected_text)
            raise RuntimeError(f"Timed out waiting for {label} in {package}")
    finally:
        # Keep the UI failure when both the test and the cleanup fail.
        active_error = sys.exc_info()[1]
        try:
            api("DELETE", path)
        except Exception as cleanup_error:
            if active_error is None:
                raise
            active_error.add_note(f"Session cleanup also failed: {cleanup_error}")
    result = "UI is readable" if expected_text is None else f"found {expected_text!r}"
    print(f"PASS: {package} {result} on {serial}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", help="Android package name (default: system Settings)")
    parser.add_argument("--expect-text", help="Exact visible text or accessibility description")
    args = parser.parse_args()
    try:
        smoke(package=args.package, expected_text=args.expect_text)
    except (RuntimeError, ValueError, OSError, URLError, subprocess.TimeoutExpired, ET.ParseError) as exc:
        sys.exit(f"FAIL: {exc}" + "".join(f"\n{note}" for note in getattr(exc, "__notes__", ())))
