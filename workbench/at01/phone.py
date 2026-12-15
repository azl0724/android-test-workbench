"""Real Appium transport shared by capture and workbench tasks. No ADB UI actions."""
import base64
import hashlib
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

PACKAGE = "com.pengyou.cloneapp"
W3C = "element-6066-11e4-a52e-4f735466cecf"
MAIN = "android.intent.action.MAIN"
LAUNCHER = "android.intent.category.LAUNCHER"


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def dump(path, obj):
    path = Path(path)
    tmp = path.with_name(path.name + ".new-" + str(os.getpid()))
    with tmp.open("w", encoding="utf-8") as out:
        json.dump(obj, out, ensure_ascii=False, indent=2)
        out.flush()
        os.fsync(out.fileno())
    tmp.replace(path)


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def adb(*args):
    p = subprocess.run([os.environ.get("AT01_ADB", "adb"), *args],
                       capture_output=True, timeout=22, text=True)
    require(p.returncode == 0, f"ADB 诊断失败，退出码 {p.returncode}")
    return p.stdout.strip()


def identify():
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
    require(model == os.environ.get("AT01_MODEL") and sdk == "34", "与指定测试机型或 SDK 不符")
    package = read("dumpsys", "package", PACKAGE)
    version = re.search(r"\bversionName=([^\s]+)", package)
    build = re.search(r"\bversionCode=(\d+)", package)
    require(version and build and (version[1], build[1]) == ("4.1.0", "763"), "测试应用未安装或版本不一致")
    activity = read("cmd", "package", "resolve-activity", "--brief", "-a", MAIN,
                    "-c", LAUNCHER, "-p", PACKAGE)
    entry = next((s for s in activity.splitlines() if s.startswith(PACKAGE + "/")), "")
    require(entry.endswith(".SplashActivity"), "桌面入口与登记不符")
    return serial, dict(model=model, sdk=sdk, app_version=version[1],
                        version_code=build[1], activity=entry, package=PACKAGE)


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


def current_nodes(xml):
    return [n.attrib for n in ET.fromstring(xml).iter()
            if n.get("package") == PACKAGE and n.get("displayed") != "false"]


def selectable(xml, query):
    """The exact visible label must be inside an enabled, actionable app row."""
    root = ET.fromstring(xml)
    parents = {child: parent for parent in root.iter() for child in parent}
    matches = [n for n in root.iter() if n.get("package") == PACKAGE and n.get("displayed") != "false"
               and exact([n.attrib], query)]
    if len(matches) != 1:
        return False
    node = matches[0]
    for _ in range(5):
        if node is None or node.get("package") != PACKAGE or node.get("enabled") != "true" or node.get("displayed") == "false":
            return False
        if node.get("clickable") == "true" or node.get("checkable") == "true":
            return True
        node = parents.get(node)
    return False


def summary(xml):
    return [{k: a.get(k, "") for k in ("resource-id", "text", "content-desc", "class",
                                        "clickable", "enabled", "bounds")}
            for a in current_nodes(xml)
            if a.get("clickable") == "true" or a.get("text") or a.get("content-desc")]


def exact(nodes, query):
    require(isinstance(query, dict) and query and
            set(query) <= {"resource-id", "text", "content-desc", "class", "clickable", "enabled"}
            and all(isinstance(v, str) and v for v in query.values()), "无效或未校准的定位条件")
    return [n for n in nodes if all(n.get(k) == v for k, v in query.items())]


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
        rpc("DELETE", "/session/" + quote(info["id"], safe=""), timeout=12)
    except RemoteError as ex:
        if "invalid session id" not in str(ex).lower():
            raise
    dump(path, {"closed": True, "at": now()})
    return "confirmed"


class Phone:
    def __init__(self, folder, guard=lambda: None):
        self.folder = Path(folder)
        self.guard = guard
        self.route = None
        self.details = {}
        self.serial = ""

    def connect(self):
        self.guard()
        self.serial, self.details = identify()
        self.guard()
        ready = rpc("GET", "/status", timeout=5)
        require(ready.get("ready", False), "Appium 未就绪")
        caps = {"platformName": "Android", "appium:automationName": "UiAutomator2",
                "appium:udid": self.serial, "appium:appPackage": PACKAGE,
                "appium:appActivity": self.details["activity"].split("/", 1)[1],
                "appium:noReset": True, "appium:fullReset": False,
                "appium:autoLaunch": False, "appium:autoGrantPermissions": False,
                "appium:preservePlatformPolicy": True,
                "appium:skipDeviceInitialization": True, "appium:skipUnlock": True,
                "appium:skipLogcatCapture": True, "appium:disableWindowAnimation": False,
                "appium:shouldTerminateApp": False,
                "appium:disableSuppressAccessibilityService": True,
                "appium:newCommandTimeout": 60}
        if os.getenv("AT01_PREINSTALLED") == "1":
            caps["appium:skipServerInstallation"] = True
        self.guard()
        marker = self.folder / "session.private.json"
        dump(marker, {"creating": now()})
        try:
            value = rpc("POST", "/session", {"capabilities": {"alwaysMatch": caps}}, timeout=90)
        except (ConnectionRefusedError, RemoteError):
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
        return rpc(method, self.route + suffix, body)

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
            event["acknowledged"] = True
            return result
        finally:
            event["ended_at"] = now()
            dump(trace, events)

    def final_snapshot(self, name):
        # A stop permits evidence reads only. Never start or resume a business action.
        reader = Phone(self.folder)
        reader.route = self.route
        require(reader.route, "没有可采样的会话")
        return reader.snapshot(name)

    def front(self):
        return self.cmd("GET", "/appium/device/current_package")

    def start(self):
        self.action("launch", "/execute/sync", {"script": "mobile: startActivity", "args": [
            {"component": self.details["activity"], "action": MAIN, "categories": [LAUNCHER],
             "stop": True, "wait": True}]})

    def source(self):
        xml = self.cmd("GET", "/source")
        ET.fromstring(xml)
        return xml

    def snapshot(self, name):
        # Keep a partial XML when the screen capture is unavailable, never fabricate a PNG.
        xml = self.source()
        (self.folder / (name + ".xml")).write_text(xml, encoding="utf-8")
        raw = base64.b64decode(self.cmd("GET", "/screenshot"), validate=True)
        require(raw.startswith(b"\x89PNG\r\n\x1a\n") and b"IEND" in raw[-16:], "Appium 截图缺失或无效")
        (self.folder / (name + ".png")).write_bytes(raw)
        dump(self.folder / (name + ".controls.json"), summary(xml))
        return xml

    def click(self, query):
        require(self.front() == PACKAGE, "点击前目标应用已切换")
        nodes = exact(current_nodes(self.source()), query)
        require(len(nodes) == 1 and nodes[0].get("enabled") == "true", "目标控件数量不唯一或不可用")
        fields = {"package": PACKAGE, **query}
        xp = "//*[" + " and ".join("@" + k + "=" + xpath_value(v) for k, v in fields.items()) + \
             " and @enabled='true' and not(@displayed='false')]"
        items = self.cmd("POST", "/elements", {"using": "xpath", "value": xp})
        require(len(items) == 1, "Appium 未找到唯一目标控件")
        el = quote(items[0][W3C], safe="")
        require(self.front() == PACKAGE, "点击前页面已切换")
        self.action("click", "/element/" + el + "/click", {})

    def back(self):
        require(self.front() == PACKAGE, "返回前目标应用已切换")
        self.action("back", "/back", {})

    def wait_for(self, predicate, seconds=12):
        deadline = time.monotonic() + seconds
        while True:
            xml = self.source()
            if predicate(current_nodes(xml)):
                return xml
            if time.monotonic() >= deadline:
                raise TimeoutError("等待目标页面超时")
            time.sleep(.32)


def consent(nodes):
    # Only the two co-present controls from the designated version identify its first-run panel.
    ok = {"resource-id": PACKAGE + ":id/tv_btn_ok", "text": "同意并继续"}
    no = {"resource-id": PACKAGE + ":id/tv_btn_no", "text": "不同意"}
    return ok if len(exact(nodes, ok)) == len(exact(nodes, no)) == 1 else None


def app_list_prompt(nodes):
    expected = ({"text": "获取已安装的应用程序"},
                {"resource-id": PACKAGE + ":id/tv_btn_ok", "text": "同意"},
                {"resource-id": PACKAGE + ":id/tv_btn_no", "text": "不同意"})
    return all(len(exact(nodes, item)) == 1 for item in expected)
