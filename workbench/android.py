"""ADB and W3C WebDriver adapter for black-box Android test runs."""

import base64
from functools import partial
import binascii
import hashlib
import os
import re
import subprocess
import time
import xml.etree.ElementTree as ET
from urllib.parse import quote

from smoke_settings import ConnectRefusedBeforeSend, DeleteHTTPUnconfirmed, adb, api, pick_device


_ELEMENT = "element-6066-11e4-a52e-4f735466cecf"
_ATTRIBUTES = {"id": "resource-id", "text": "text", "desc": "content-desc"}
_PACKAGE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)*")
_LAUNCHER = "android.intent.category.LAUNCHER"
_MAIN = "android.intent.action.MAIN"


_EXIT_CODES = {4: ("process_crash", "CRASH"), 5: ("process_crash", "CRASH_NATIVE"),
               6: ("process_anr", "ANR")}
_EXIT_NAMES = {"CRASH": 4, "APP CRASH": 4, "JAVA CRASH": 4,
               "CRASH NATIVE": 5, "NATIVE CRASH": 5, "APP CRASH NATIVE": 5,
               "ANR": 6, "APP NOT RESPONDING": 6, "APPLICATION NOT RESPONDING": 6}


def _parse_exit_records(output, package):
    """Read structured ApplicationExitInfo fields, excluding descriptions and traces."""
    records = {}
    owner = None
    for section in re.split(r"(?im)^[ \t]*package:[ \t]*([A-Za-z0-9_.]+)[ \t]*\r?$", output):
        if _PACKAGE.fullmatch(section):
            owner = section
            continue
        if owner is not None and owner != package:
            continue
        for record in re.split(r"(?im)^[ \t]*ApplicationExitInfo\s*(?:#\d+)?\s*[:(]", section)[1:]:
            fields = re.split(r"(?i)\b(?:description|trace)\s*=", record, maxsplit=1)[0]
            proc = re.search(r"\b(?:process|processName)\s*=\s*([\w.:]+)", fields)
            timestamp = re.search(r"\btimestamp\s*=\s*(\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d(?:[.,]\d+)?|\d{10,})", fields)
            reason = re.search(r"\breason\s*=\s*([^\r\n]+?)(?=\s+\w+\s*=|[\r\n]|$)", fields)
            if not proc or not timestamp or not reason:
                continue
            process = proc[1]
            if process != package and not process.startswith(package + ":"):
                continue
            code = re.match(r"(\d+)\b", reason[1])
            if code:
                code = int(code[1])
            else:
                label = re.sub(r"[^A-Z]+", " ", reason[1].upper()).strip().removeprefix("REASON ")
                code = _EXIT_NAMES.get(label)
            if code not in _EXIT_CODES:
                continue
            pid = re.search(r"\bpid\s*=\s*(\d+)", fields)
            kind, name = _EXIT_CODES[code]
            stamp = timestamp[1]
            identity = "|".join((process, stamp, pid[1] if pid else "", name))
            key = hashlib.sha256(identity.encode()).hexdigest()[:24]
            records[key] = {"key": key, "kind": kind,
                            "detail": f"Android ApplicationExitInfo {name} · {process} · {stamp}"}
    return list(records.values())


def _literal(value):
    """Encode arbitrary exact text as an XPath 1.0 literal."""
    if "'" not in value:
        return f"'{value}'"
    if '"' not in value:
        return f'"{value}"'
    return "concat(" + ', "\'", '.join("'" + part + "'" for part in value.split("'")) + ")"


def _selector(selector):
    if not isinstance(selector, dict) or len(selector) != 1:
        raise ValueError("Expected a selector with one of id, text, desc")
    key, value = next(iter(selector.items()))
    if key not in _ATTRIBUTES or not isinstance(value, str) or not value.strip():
        raise ValueError("Expected a non-empty string selector for id, text or desc")
    return f"@{_ATTRIBUTES[key]}={_literal(value)}"


class AndroidDevice:
    def __init__(self, package, serial=None, *, appium_port=4723):
        if not isinstance(package, str) or not _PACKAGE.fullmatch(package):
            raise ValueError("Invalid Android package name")
        self.package = package
        if type(appium_port) is not int or not 1 <= appium_port <= 65535:
            raise ValueError("Invalid local Appium port")
        self._api = partial(api, port=appium_port) if appium_port != 4723 else api
        self.metadata = {"package": package}
        self._serial = serial
        self._active_serial = None
        self._exit_baseline = None
        self._exit_unavailable = False
        self._path = None
        self._activity = None
        self._dirty = True
        self.session_creation = "not_sent"
        self.cleanup_result = None

    def __enter__(self):
        if self._path is not None:
            raise RuntimeError("This device already has an active session")
        requested = self._serial or os.environ.get("ANDROID_SERIAL")
        listing = adb("devices", "-l")
        serial = pick_device(listing, requested)
        output = adb("-s", serial, "shell", "cmd", "package", "resolve-activity", "--brief",
                     "-a", _MAIN, "-c", _LAUNCHER, "-p", self.package)
        resolved = re.search(r"(?m)^([\w.]+)/([\w.$]+)\s*$", output)
        if not resolved or resolved[1] != self.package:
            raise RuntimeError(f"Could not resolve launcher for {self.package}")
        self._activity = resolved[2]
        details = adb("-s", serial, "shell", "dumpsys", "package", self.package)
        version = re.search(r"(?m)^\s*versionName=([^\r\n]+)", details)
        self.metadata.update(
            version=version[1].strip() if version else "unknown",
            android_version=adb("-s", serial, "shell", "getprop", "ro.build.version.release"),
            model=adb("-s", serial, "shell", "getprop", "ro.product.model"),
        )
        caps = {
            "platformName": "Android",
            "appium:automationName": "UiAutomator2",
            "appium:udid": serial,
            "appium:appPackage": self.package,
            "appium:appActivity": self._activity,
            "appium:noReset": True,
            "appium:autoLaunch": False,
        }
        self.session_creation = "unknown"
        try:
            session = self._api("POST", "/session", {"capabilities": {"alwaysMatch": caps}})
        except ConnectRefusedBeforeSend:
            self.session_creation = "not_sent"
            raise
        if not isinstance(session, dict) or not isinstance(session.get("sessionId"), str) or not session["sessionId"]:
            raise RuntimeError("Appium did not return a session ID")
        self._active_serial = serial
        self._exit_baseline = None
        self._exit_unavailable = False
        self._path = "/session/" + quote(session["sessionId"], safe="")
        self._dirty = True
        self.session_creation = "confirmed"
        return self

    def __exit__(self, exc_type, exc, traceback):
        try:
            self.cleanup_result = "delete_unconfirmed"
            if self._request("DELETE", "") is not None:
                self.cleanup_result = "delete_invalid_receipt"
                raise RuntimeError(self.cleanup_result)
            self.cleanup_result = "delete_acknowledged"
        except (Exception, KeyboardInterrupt) as cleanup_error:
            if isinstance(cleanup_error, TimeoutError):
                self.cleanup_result = "delete_timeout"
            elif isinstance(cleanup_error, DeleteHTTPUnconfirmed):
                self.cleanup_result = str(cleanup_error)
            elif isinstance(cleanup_error, KeyboardInterrupt):
                self.cleanup_result = "delete_interrupted_KeyboardInterrupt"
                if exc is None:
                    raise
            if exc is None:
                raise RuntimeError(self.cleanup_result) from cleanup_error
            exc.add_note(f"Session cleanup also failed: {cleanup_error}")
        finally:
            self._path = None

    def _request(self, method, suffix, body=None):
        if self._path is None:
            raise RuntimeError("Device session is closed")
        if body is None:
            return self._api(method, self._path + suffix)
        return self._api(method, self._path + suffix, body)

    def _mobile(self, name, **args):
        return self._request("POST", "/execute/sync", {"script": f"mobile: {name}", "args": [args]})

    def foreground(self):
        return self._mobile("getCurrentPackage")

    def exit_events(self):
        """Return target crashes/ANRs first seen after the initial successful baseline."""
        if self._path is None:
            raise RuntimeError("Device session is closed")
        if self._exit_unavailable:
            return []
        try:
            output = adb("-s", self._active_serial, "shell", "dumpsys", "activity", "exit-info",
                         self.package)
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            return []
        if "ACTIVITY MANAGER PROCESS EXIT INFO" not in output and "ApplicationExitInfo" not in output:
            if re.search(r"(?i)unknown command|unknown argument|bad activity command|permission denial", output):
                self._exit_unavailable = True
            return []
        events = _parse_exit_records(output, self.package)
        if self._exit_baseline is None:
            self._exit_baseline = {event["key"] for event in events}
        return [event for event in events if event["key"] not in self._exit_baseline]

    def _require_target(self):
        current = self.foreground()
        if current != self.package:
            raise RuntimeError(f"Action blocked outside target package: {current}")

    def restart(self):
        # Activity Manager's -S stops the package before launching. Local app data survives.
        self._mobile("startActivity", action=_MAIN, categories=[_LAUNCHER],
                     component=f"{self.package}/{self._activity}", stop=True, wait=True)
        self._dirty = True

    def _read_tree(self):
        xml = self._request("GET", "/source")
        if not isinstance(xml, str) or not xml:
            raise RuntimeError("Device returned an empty UI tree")
        ET.fromstring(xml)
        return xml

    def source(self):
        # After a transition, allow animations/loading to settle. Dynamic views stay bounded.
        last = self._read_tree()
        if self._dirty:
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                time.sleep(0.2)
                current = self._read_tree()
                if last == current:
                    break
                last = current
            self._dirty = False
        return last

    def _one(self, predicate):
        self._require_target()
        xpath = f"//*[@package={_literal(self.package)} and not(@displayed='false') and {predicate}]"
        matches = self._request("POST", "/elements", {"using": "xpath", "value": xpath})
        if not isinstance(matches, list):
            raise RuntimeError("Device returned an invalid element list")
        if len(matches) != 1:
            raise RuntimeError(f"Expected one visible matching element; found {len(matches)}")
        key = matches[0].get(_ELEMENT) if isinstance(matches[0], dict) else None
        if not isinstance(key, str) or not key:
            raise RuntimeError("Element has no W3C ID")
        return key

    def tap(self, selector):
        return self.tap_dispatched(selector, lambda send: send())

    def tap_dispatched(self, selector, dispatch):
        element = quote(self._one(_selector(selector)), safe="")
        self._require_target()
        dispatch(lambda: self._request("POST", f"/element/{element}/click", {}))
        self._dirty = True

    def tap_observed(self, selector, validate_source, session, dispatch):
        """Dispatch to the original W3C handle only; never relocate on failure."""
        if self.session_fingerprint() != session:
            raise RuntimeError("navigation_session_changed")
        element = quote(self._one(_selector(selector)), safe="")
        key, value = next(iter(selector.items()))
        prefix = f"/element/{element}"
        if (self._request("GET", prefix + "/attribute/" + _ATTRIBUTES[key]) != value
                or self._request("GET", prefix + "/enabled") is not True):
            raise RuntimeError("navigation_element_changed")
        self._require_target()
        validate_source(self.source())
        if self.session_fingerprint() != session:
            raise RuntimeError("navigation_session_changed")
        dispatch(lambda: self._request("POST", prefix + "/click", {}))
        self._dirty = True

    def input(self, selector, text):
        if not isinstance(text, str):
            raise ValueError("Input must be text")
        element = quote(self._one(_selector(selector)), safe="")
        self._require_target()
        self._request("POST", f"/element/{element}/clear", {})
        self._require_target()
        try:
            self._request("POST", f"/element/{element}/value", {"text": text})
        except RuntimeError:
            # Server responses can include typed text. Keep it out of shared reports.
            raise RuntimeError("Could not set text on the selected field") from None
        self._dirty = True

    def scroll_dispatched(self, direction, dispatch):
        return self.scroll(direction, dispatch=dispatch)

    def scroll(self, direction, *, dispatch=None):
        if direction not in ("up", "down", "left", "right"):
            raise ValueError("Invalid scroll direction")
        element = self._one("@scrollable='true'")
        self._require_target()
        def send():
            return self._mobile("scrollGesture", elementId=element, direction=direction, percent=0.8)
        more = dispatch(send) if dispatch is not None else send()
        self._dirty = True
        return more

    def back(self):
        self._require_target()
        self._request("POST", "/back", {})
        self._dirty = True

    def screenshot(self):
        return self._png(self._request("GET", "/screenshot"))

    def session_fingerprint(self):
        if not self._path:
            raise RuntimeError("No active Appium session")
        return hashlib.sha256(self._path.encode()).hexdigest()

    @staticmethod
    def _png(encoded):
        try:
            png = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError, binascii.Error) as exc:
            raise RuntimeError("Invalid screenshot payload") from exc
        if not png.startswith(b"\x89PNG\r\n\x1a\n"):
            raise RuntimeError("Device screenshot is not PNG")
        return png
