"""Open Android Settings and verify its accessibility tree using Appium."""

import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def adb(*args):
    result = subprocess.run(
        ["adb", *args], capture_output=True, timeout=30, encoding="utf-8", errors="replace"
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip() or "ADB failed")
    return result.stdout.strip()


def pick_device(listing, requested):
    devices = {}
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) >= 2 and not line.startswith(("List of devices", "*")):
            devices[fields[0]] = fields[1]
    if requested:
        if devices.get(requested) != "device":
            raise RuntimeError(f"{requested}: {devices.get(requested, 'not connected')}")
        return requested
    ready = [serial for serial, state in devices.items() if state == "device"]
    if len(ready) != 1:
        raise RuntimeError(f"Expected one ready device; found {len(ready)}. "
                           "Check adb devices -l or set ANDROID_SERIAL.")
    return ready[0]


def api(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    request = Request("http://127.0.0.1:4723" + path, data=data, method=method,
                      headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=120) as response:
            return json.load(response)["value"]
    except HTTPError as exc:
        raise RuntimeError(f"{method} {path}: {exc.read().decode(errors='replace')}") from exc


def readable(xml, package):
    return any(
        node.get("package") == package and node.get("displayed") != "false"
        and any(node.get(key, "").strip() for key in ("text", "content-desc"))
        for node in ET.fromstring(xml).iter()
    )


def smoke():
    serial = pick_device(adb("devices", "-l"), os.environ.get("ANDROID_SERIAL"))
    action = "android.settings.SETTINGS"
    output = adb("-s", serial, "shell", "cmd", "package", "resolve-activity",
                 "--brief", "-a", action)
    component = re.search(r"(?m)^([\w.]+)/([\w.$]+)\s*$", output)
    if not component:
        raise RuntimeError(f"Could not resolve Settings: {output}")
    package, activity = component.groups()
    caps = {
        "platformName": "Android", "appium:automationName": "UiAutomator2",
        "appium:udid": serial, "appium:noReset": True, "appium:autoLaunch": False,
        "appium:appPackage": package, "appium:appActivity": activity,
    }
    session = api("POST", "/session", {"capabilities": {"alwaysMatch": caps}})
    path = "/session/" + session["sessionId"]
    try:
        api("POST", path + "/execute/sync", {"script": "mobile: startActivity",
            "args": [{"component": package + "/" + activity, "action": action, "wait": True}]})
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if readable(api("GET", path + "/source"), package):
                break
            time.sleep(0.5)
        else:
            raise RuntimeError(f"No visible labeled node for {package} within 20 seconds")
    finally:
        # Keep the UI failure when both the test and the cleanup fail.
        active_error = sys.exc_info()[1]
        try:
            api("DELETE", path)
        except Exception as cleanup_error:
            if active_error is None:
                raise
            active_error.add_note(f"Session cleanup also failed: {cleanup_error}")
    print(f"PASS: {package} UI is readable on {serial}")


if __name__ == "__main__":
    try:
        smoke()
    except (RuntimeError, OSError, URLError, subprocess.TimeoutExpired, ET.ParseError) as exc:
        sys.exit(f"FAIL: {exc}" + "".join(f"\n{note}" for note in getattr(exc, "__notes__", ())))
