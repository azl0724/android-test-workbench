"""Real Appium transport shared by capture and workbench tasks. No ADB UI actions."""
import base64
import http.client
import json
import os
import re
import subprocess
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from .common import put as dump, read as load, sha as digest, require
from .screen import interpret, navigation_view


OBSERVATION_RETRY_MS = 1100
CAPTURE_REASONS = {
    'foreground': '前台应用与目标不一致，已停止采集',
    'tree': '界面结构无法归属到单一目标应用，已停止采集',
    'barrier': '截图前检测到阻断界面，已停止采集',
    'post_barrier': '截图后检测到阻断界面，已丢弃本次采样',
    'drift': '截图前后页面状态不一致，已丢弃不匹配的采样',
    'invalid': '无法确认页面或状态，已停止采集',
}


class OutsideTarget(RuntimeError):
    """Only a fixed category may cross the sample's privacy boundary."""

    def __init__(self, code='invalid'):
        self.code = code if code in CAPTURE_REASONS else 'invalid'
        self.retry_spent = True
        super().__init__(CAPTURE_REASONS[self.code])


def target_tree(xml, package):
    packages = {n.get('package') for n in ET.fromstring(xml).iter() if n.get('package')}
    return packages == {package}

W3C = "element-6066-11e4-a52e-4f735466cecf"
MAIN = "android.intent.action.MAIN"
LAUNCHER = "android.intent.category.LAUNCHER"


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def adb(*args):
    p = subprocess.run([os.environ.get("AT01_ADB", "adb"), *args],
                       capture_output=True, timeout=45, text=True)
    require(p.returncode == 0, f"ADB 诊断失败，退出码 {p.returncode}")
    return p.stdout.strip()



def identify(package):
    require(re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+', package), '无效的应用包名')
    serials = [parts[0] for row in adb("devices", "-l").splitlines()
               if len(parts := row.split()) > 1 and parts[1] == "device"]
    serial = os.environ.get("ANDROID_SERIAL")
    if not serial and len(serials) == 1:
        serial = serials[0]
    require(serial in serials, "未选定唯一在线设备，请核对现有 ADB 连接")
    def read(*cmd):
        return adb("-s", serial, "shell", *cmd)
    model = read("getprop", "ro.product.model")
    sdk = read("getprop", "ro.build.version.sdk")
    require(model and sdk and model == os.environ.get("AT01_MODEL", model), "设备机型不一致")
    info = read("dumpsys", "package", package)
    version = re.search(r"\bversionName=([^\s]+)", info)
    build = re.search(r"\bversionCode=(\d+)", info)
    require(version and build, "目标未安装或版本无法解析")
    result = read("cmd", "package", "resolve-activity", "--brief", "-a", MAIN, "-c", LAUNCHER, "-p", package)
    entry = next((s.strip() for s in result.splitlines() if s.strip().startswith(package + "/")), "")
    require(re.fullmatch(re.escape(package)+r"/[A-Za-z0-9_.$]+", entry), "无法解析启动入口")
    return serial, dict(model=model, sdk=sdk, app_version=version[1],
                        version_code=build[1], activity=entry, package=package)


class RemoteError(RuntimeError):
    pass


def rpc(method, path, body=None, timeout=20):
    c = http.client.HTTPConnection("127.0.0.1", int(os.getenv("AT01_APPIUM_PORT", "4723")), timeout)
    try:
        content = None if body is None else json.dumps(body, ensure_ascii=False).encode()
        c.request(method, path, content, {"Content-Type": "application/json; charset=utf-8"})
        r = c.getresponse()
        payload = json.loads(r.read())
        value = payload.get("value")
        if not 200 <= r.status < 300 or isinstance(value, dict) and value.get("error"):
            detail = value if isinstance(value, dict) else {}
            raise RemoteError(f"{r.status} {detail.get('error', '')}: {str(detail.get('message', 'Appium error'))[:420]}")
        return value
    finally:
        c.close()


def xpath_value(v):
    if "'" not in v:
        return "'" + v + "'"
    return "concat(" + ", \"'\", ".join("'" + a + "'" for a in v.split("'")) + ")"


def release(folder):
    # The only session we may delete is the one returned by our POST, recorded locally.
    path = Path(folder) / "session.private.json"
    if not path.exists():
        return "not_created"
    info = load(path)
    if info.get("closed"):
        return "confirmed"
    if not info.get("id"):
        return "unknown"
    try:
        rpc("DELETE", "/session/" + quote(info["id"], safe=""), timeout=40)
    except RemoteError as ex:
        if "invalid session id" not in str(ex).lower():
            raise
    dump(path, {"closed": True, "at": now()})
    return "confirmed"


class Phone:
    def __init__(self, folder, guard=lambda: None, *, interpreter=interpret):
        self.folder = Path(folder)
        self.guard = guard
        self.interpret = interpreter
        self.scoped = interpreter is navigation_view
        self.route = None
        self.details = {}
        self.serial = ""

    def connect(self, target):
        self.guard()
        self.serial, self.details = identify(target['package'])
        require(self.details == target, "应用版本或设备发生改变")
        self.package = target['package']
        self.guard()
        ready = rpc("GET", "/status", timeout=5)
        require(ready.get("ready", False), "Appium 未就绪")
        caps = {"platformName": "Android", "appium:automationName": "UiAutomator2",
                "appium:udid": self.serial, "appium:appPackage": self.package,
                "appium:appActivity": self.details["activity"].split("/", 1)[1],
                "appium:noReset": True, "appium:fullReset": False,
                "appium:autoLaunch": False, "appium:autoGrantPermissions": False,
                "appium:preservePlatformPolicy": True,
                "appium:skipDeviceInitialization": True, "appium:skipUnlock": True,
                "appium:skipLogcatCapture": True, "appium:disableWindowAnimation": False,
                "appium:shouldTerminateApp": False,
                "appium:disableSuppressAccessibilityService": True,
                "appium:newCommandTimeout": 60}
        self.guard()
        marker = self.folder / "session.private.json"
        dump(marker, {"creating": now()})
        try:
            value = rpc("POST", "/session", {"capabilities": {"alwaysMatch": caps}}, timeout=90)
        except (ConnectionRefusedError, RemoteError) as exc:
            # An error response after a POST cannot rule out a live session.
            if not self.scoped or isinstance(exc, ConnectionRefusedError):
                marker.unlink(missing_ok=True)
            raise
        sid = value["sessionId"]
        require(isinstance(sid, str) and sid, "建会话未取得有效回执")
        self.route = "/session/" + quote(sid, safe="")
        dump(marker, {"id": sid, "at": now()})
        self.details["session_alias"] = digest(sid.encode())[:18]
        return self.details

    def cmd(self, method, suffix, body=None):
        self.guard()
        timeout = 90 if suffix == '/screenshot' else 45
        try:
            return rpc(method, self.route + suffix, body, timeout=timeout)
        except TimeoutError as exc:
            raise TimeoutError(f'{method} {suffix} 等待超过 {timeout} 秒') from exc

    def action(self, action, suffix, body):
        self.guard()
        trace = self.folder / "actions.json"
        events = load(trace) if trace.exists() else []
        event = dict(action=action, requested_at=now())
        events.append(event)
        dump(trace, events)
        try:
            self.guard()
        except BaseException:
            event["cancelled_before_send"] = True
            dump(trace, events)
            raise
        event["sent_at"] = now()
        try:
            result = self.cmd("POST", suffix, body)
            if self.scoped and action == 'scroll':
                require(type(result) is bool, '驱动未确认滚动结果')
                event['can_scroll_more'] = result
            event["acknowledged"] = True
            return result
        finally:
            event["ended_at"] = now()
            dump(trace, events)

    def front(self):
        return self.cmd("GET", "/appium/device/current_package")

    def start(self):
        self.action("launch", "/execute/sync", {"script": "mobile: startActivity", "args": [
            {"component": self.details["activity"], "action": MAIN, "categories": [LAUNCHER],
             "stop": True, "wait": True}]})

    def source(self):
        if self.scoped:
            self.require_foreground()
        xml = self.cmd("GET", "/source")
        if self.scoped:
            if not target_tree(xml, self.package):
                raise OutsideTarget('tree')
            self.require_foreground()
        else:
            ET.fromstring(xml)
        return xml

    def require_foreground(self):
        if self.front() != self.package:
            raise OutsideTarget('foreground')

    def observe(self, launching=False, *, after_drift=False):
        # A transport timeout never causes a second tap. Only retry observations.
        pending = self.folder / 'pending.xml'
        # A resample consumes the same second attempt as a transport retry.
        for attempt in range(int(after_drift), 2):
            try:
                return self._observe(launching and not attempt, pending)
            except OutsideTarget as exc:
                exc.retry_spent = bool(attempt)
                raise
            except (TimeoutError, ConnectionError, RemoteError) as error:
                if attempt:
                    raise
                log = self.folder / 'observation-retries.json'
                retries = load(log) if log.exists() else []
                retries.append(dict(at=now(), error=type(error).__name__,
                                    message='' if self.scoped else str(error)[:180]))
                dump(log, retries)
                self.guard()
                time.sleep(OBSERVATION_RETRY_MS / 1000)
        raise RuntimeError('页面采样失败')

    def _observe(self, launching, pending):
        # Wait through the splash or transitions. Ignore changing geometry.
        time.sleep(1.35 if launching else .24)
        last = None
        for i in range(6):
            xml = self.source()
            if not self.scoped:
                dump(pending, xml.encode())
            front = self.front()
            view = self.interpret(xml, self.package, front)
            if self.scoped:
                if front != self.package:
                    raise OutsideTarget('foreground')
                if not target_tree(xml, self.package):
                    raise OutsideTarget('tree')
                if view.barrier:
                    raise OutsideTarget('barrier')
                if not view.page or not view.state:
                    raise OutsideTarget()
            if last == (view.state, view.barrier) and (view.choices or view.barrier or i >= 4):
                break
            last = (view.state, view.barrier)
            time.sleep(.34)
        if self.scoped:
            self.require_foreground()
        png = base64.b64decode(self.cmd('GET', '/screenshot'), validate=True)
        image_ok = png.startswith(b'\x89PNG\r\n\x1a\n') and b'IEND' in png[-16:]
        if self.scoped:
            self.require_foreground()
            # Never write an unpaired or out-of-scope observation, even as a temporary XML.
            fresh = self.interpret(self.source(), self.package, self.package)
            if fresh.barrier:
                raise OutsideTarget('post_barrier')
            if not fresh.page or not fresh.state:
                raise OutsideTarget()
            if not image_ok:
                raise OutsideTarget()
            if fresh.state != view.state:
                raise OutsideTarget('drift')
        require(image_ok, '无效截图')
        return view, xml.encode(), png, front

    def operate(self, operation, current):
        if operation == 'launch':
            return self.start()
        if self.scoped:
            self.require_foreground()
        if operation == 'back':
            require(self.front() == self.package, '跨应用，禁止返回动作')
            return self.action('back', '/back', {})
        sel = operation['selector']
        attrs = {'package': self.package, **sel['attrs']}
        terms = ['@' + k + '=' + xpath_value(v) for k, v in attrs.items()]
        if 'child' in sel:
            q = xpath_value(sel['child'])
            terms.append(f'.//*[@text={q} or @content-desc={q}]')
        prop = 'clickable' if operation['kind'] == 'tap' else 'scrollable'
        terms += ["@enabled='true'", "not(@displayed='false')", "@"+prop+"='true'"]
        xp = "//*[" + " and ".join(terms) + "]"
        matches = self.cmd('POST', '/elements', {'using': 'xpath', 'value': xp})
        require(len(matches) == 1, '实时定位不唯一')
        element = matches[0][W3C]
        fresh = self.interpret(self.source(), self.package, self.front())
        require(fresh.state == current.state and not fresh.barrier and
                operation in fresh.choices and not operation['reason'], '动作前页面或风险发生变化')
        if operation['kind'] == 'tap':
            return self.action('tap', '/element/' + quote(element, safe='') + '/click', {})
        return self.action('scroll', '/execute/sync', {'script': 'mobile: scrollGesture', 'args': [
            {'elementId': element, 'direction': 'down', 'percent': 0.8 if self.scoped else 0.72}]})
