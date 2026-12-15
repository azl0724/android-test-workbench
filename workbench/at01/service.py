"""Foreground daemon for one Mac. The browser is an optional client."""
import argparse
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from .phone import PACKAGE, now, dump, load, release, digest, identify, require
from .records import TERMINAL, finish

HERE = Path(__file__).resolve().parent
BUILD = digest(b"\0".join(p.read_bytes() for p in sorted([*HERE.glob("*.py"), HERE/"index.html"])))[:16]
FLOWS = {"flow-01":"AT-01","flow-01-prompt":"AT-01-PRE","flow-02":"AT-02"}
ID = re.compile("[a-f0-9]{16}")


class Busy(Exception):
    pass


class Manager:
    def __init__(self, root, flow, alias, identity, deadline=240, grace=10, extra_flows=()):
        self.root, self.alias, self.identity = root, alias, identity
        self.deadline, self.grace = deadline, grace
        self.mutex = threading.RLock()
        self.proc = None
        self.active = None
        self.shutdown = False
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lease = (root / "device.lock").open("a+")
        fcntl.flock(self.lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        require(flow["id"] in FLOWS and flow["package"] == PACKAGE, "未知流程")
        self.flow = flow
        self.code = FLOWS[flow["id"]]
        self.extras = {}
        for other in extra_flows:
            code = FLOWS.get(other["id"])
            require(code in ("AT-01","AT-02") and code != self.code and code not in self.extras
                    and other["package"] == PACKAGE and other["app_version"] == flow["app_version"],
                    "流程重复或应用版本不符")
            self.extras[code] = other
        self.index = []
        self.uncertain = []
        for f in sorted(root.glob("*/task.json"), key=lambda p:p.stat().st_mtime):
            if not ID.fullmatch(f.parent.name):
                continue
            t = load(f)
            if t["status"] not in TERMINAL:
                for step in t["steps"]:
                    if step.get("status") == "running":
                        step.update(status="failed", error="工作台服务重启")
                t.update(status="failed", error="工作台服务重启，原任务已终止")
                self.close_session(f.parent, t)
                finish(f.parent, t)
            if t.get("cleanup") == "unknown":
                self.uncertain.append(t["id"])
            self.index.insert(0, t["id"])
        dump(root/"index.json", self.index)

    def read(self, key):
        if not ID.fullmatch(key) or not (self.root / key / "task.json").is_file():
            raise KeyError(key)
        return load(self.root / key / "task.json")

    def close_session(self, folder, t):
        try:
            t["cleanup"] = release(folder)
        except Exception as error:
            t.update(cleanup="unknown", cleanup_error=str(error)[:360])

    def new(self, body, parent=None):
        with self.mutex:
            if self.active or self.shutdown:
                raise Busy("设备被占用")
            for prev in self.uncertain[:]:
                try:
                    if release(self.root/prev) != "confirmed":
                        raise Busy("上次建会话结果待核，未重复发送")
                except (OSError, RuntimeError) as exc:
                    raise Busy("上次会话尚未确认清理") from exc
                self.uncertain.remove(prev)
            choices = {self.code:self.flow, **self.extras}
            if parent:
                prev = self.read(parent)
                require(prev["status"] in TERMINAL and prev["device"] == self.alias, "原任务尚未结束或设备不匹配")
                require(prev["device_key"] == self.identity and prev["build"] == BUILD,
                        "设备或工作台构建不同，请发起新任务")
                flow = load(self.root/parent/"flow.json")
                require(prev["flow"] in choices and flow["id"] == choices[prev["flow"]]["id"],
                        "原任务的流程当前未加载")
                require(flow["app_version"] == prev["expected_version"], "版本不一致")
                kind = prev["experiment"]
            else:
                code = body.get("flow")
                require(isinstance(code, str), "任务流程无效")
                code = FLOWS.get(code,code)
                require(body.get("package") == PACKAGE and body.get("device") == self.alias
                        and code in choices, "任务参数不匹配")
                flow = choices[code]
                kind = body.get("experiment", "normal")
                require(kind in ("normal", "wrong_assertion"), "未知实验")
            key = uuid.uuid4().hex[:16]
            folder = self.root / key
            folder.mkdir(mode=0o700)
            dump(folder/"flow.json", flow)
            fv = digest((folder/"flow.json").read_bytes())[:16]
            if parent:
                require(fv == prev["flow_version"], "原流程记录已变更")
            t = dict(id=key, retest_of=parent, flow=FLOWS[flow["id"]], flow_id=flow["id"], flow_version=fv,
                     experiment=kind, device=self.alias, device_key=self.identity,
                     build=BUILD, expected_version=flow["app_version"], package=PACKAGE,
                     status="starting", current_step="正在连接设备", started_at=now(), steps=[])
            dump(folder/"task.json", t)
            self.index.insert(0, key)
            dump(self.root/"index.json", self.index)
            self.active = key
            try:
                with (folder/"worker.log").open("wb") as output:
                    self.proc = subprocess.Popen(
                        [sys.executable, "-B", "-m", "workbench.at01.worker", str(folder), str(os.getpid())],
                        cwd=HERE.parents[1], start_new_session=True, stdin=subprocess.DEVNULL,
                        stdout=output, stderr=subprocess.STDOUT, pass_fds=(self.lease.fileno(),))
                threading.Thread(target=self.watch, args=(self.proc, folder), daemon=False).start()
            except Exception as exc:
                t.update(status="error", error=str(exc)[:300], cleanup="not_created")
                finish(folder, t)
                self.active = self.proc = None
            return key

    def stop(self, key):
        with self.mutex:
            if key != self.active:
                return self.read(key)["status"]
            flag = self.root / key / "stop"
            if not flag.exists():
                flag.write_text(now(), encoding="utf-8")
                if self.proc.poll() is None:
                    try:
                        self.proc.send_signal(signal.SIGTERM)
                    except ProcessLookupError:
                        pass
            return "stopping"


    def watch(self, proc, folder):
        end = time.monotonic() + self.deadline
        kill_at = None
        timeout = killed = False
        while proc.poll() is None:
            if time.monotonic() >= end and not (folder/"stop").exists():
                timeout = True
                self.stop(folder.name)
            if (folder/"stop").exists():
                if kill_at is None:
                    # Let the one outstanding session request finish so the parent can
                    # delete precisely that session even when stopped during setup.
                    marker = folder/"session.private.json"
                    creating = marker.exists() and "creating" in load(marker)
                    kill_at = time.monotonic() + (95 if creating else self.grace)
                if (folder/"session.private.json").exists() and "id" in load(folder/"session.private.json"):
                    kill_at = min(kill_at, time.monotonic() + self.grace)
                if time.monotonic() >= kill_at:
                    killed = True
                    proc.kill()
                    break
            time.sleep(.1)
        code = proc.wait()
        try:
            t = self.read(folder.name)
            self.close_session(folder, t)
            t.update(cleanup_at=now(), process_exit=code, forced_kill=killed)
            if t["cleanup"] == "unknown":
                self.uncertain.append(folder.name)
            with self.mutex:
                outcome = t.pop("outcome", "error")
                if timeout:
                    t.update(status="failed", error="执行时间超限")
                elif (folder/"stop").exists():
                    t.update(status="stopped", stop_requested_at=(folder/"stop").read_text(encoding="utf-8"))
                elif code not in (0, 2) or (outcome == "passed" and code != 0):
                    t.update(status="error", error=f"执行器意外退出 {code}")
                else:
                    t.update(status=outcome)
                if t["cleanup"] != "confirmed" and t["status"] == "passed":
                    t.update(status="failed", error="清理未确认")
                for s in t["steps"]:
                    if s["status"] == "running":
                        s["status"] = t["status"] if t["status"] != "passed" else "failed"
                finish(folder, t)
                self.active = self.proc = None
        except Exception as ex:
            with self.mutex:
                try:
                    t = self.read(folder.name)
                    t.update(status="error", process_exit=code, error="结果保存失败 " + str(ex)[:240])
                    dump(folder/"task.json", t)
                finally:
                    self.active = self.proc = None



class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, result):
        media = "text/html" if isinstance(result, bytes) else "application/json"
        data = result if isinstance(result, bytes) else json.dumps(result, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", media + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(data)

    def respond(self):
        try:
            host = self.headers.get('Host')
            port = self.server.server_port
            allowed = (f"localhost:{port}", f"127.0.0.1:{port}")
            if host not in allowed or self.headers.get("Origin", "http://"+host) != "http://"+host:
                return self.reply(403, {"error":"仅限本机工作台"})
            s = self.server.manager
            route = urlsplit(self.path).path
            if self.command == "HEAD" and route == "/":
                self.send_response(200)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Latest-Task", s.index[0] if s.index else "")
                self.end_headers()
                return
            if self.command == "GET" and route == "/":
                page = (HERE/"index.html").read_text(encoding="utf-8")
                config = json.dumps(dict(alias=s.alias, package=PACKAGE, flow=s.code, flows=[s.code,*s.extras], build=BUILD, history=s.index[:25]), ensure_ascii=True)
                if s.code == "AT-02":
                    page = page.replace("AT-01　/", "AT-02　/").replace("验证待选应用列表与返回", "验证用户中心与系统返回")
                    page = page.replace("打开应用，检查首页和待选列表，再按系统返回。保留每一步的截图、控件和断言。",
                                        "打开 Clone App，核对用户中心标题与返回控件，按系统返回并比对首页分身清单。未测试添加克隆和待选应用列表。")
                if s.code == "AT-01-PRE":
                    page = page.replace("AT-01　/", "AT-01-PRE　/").replace("验证待选应用列表与返回", "验证确认页与系统返回")
                    page = page.replace("打开应用，检查首页和待选列表，再按系统返回。保留每一步的截图、控件和断言。",
                                        "仅检查应用列表收集提示，两个按钮均不点击。未进入待选列表，不计入 AT-01 通过。")
                return self.reply(200, page.replace("__AT01_CONFIG__", config.replace("<", "\\u003c")).encode())
            if self.command == "POST":
                n = int(self.headers.get("Content-Length", 0))
                if n < 0 or n > 4096 or self.headers.get_content_type() != "application/json":
                    return self.reply(400, {"error":"请发送 JSON"})
                body = json.loads(self.rfile.read(n) if n else b"{}")
                require(isinstance(body, dict), "请求无效")
                if route == "/api/tasks":
                    return self.reply(202, {"id": s.new(body)})
            match = re.fullmatch(r"/api/tasks/([a-f0-9]{16})(?:/(report\.html|stop|retest))?", route)
            if not match:
                return self.reply(404, {"error":"入口不存在"})
            key, op = match.groups()
            if self.command == "POST":
                if op == "stop":
                    return self.reply(202, {"id":key, "status":s.stop(key)})
                if op == "retest":
                    return self.reply(202, {"id":s.new({}, parent=key)})
            if self.command == "GET":
                with s.mutex:
                    t = s.read(key)
                    if op is None:
                        t["latest_id"] = s.index[0]
                        t.pop("device_key", None)
                        if s.active == key and (s.root/key/"stop").exists():
                            t.update(status="stopping", current_step="正在停止并清理")
                        return self.reply(200, t)
                    if op == "report.html":
                        if t["status"] not in TERMINAL:
                            return self.reply(409, {"error":"任务还未完成"})
                        report = (s.root/key/"report.html").read_bytes()
                if op == "report.html":
                    return self.reply(200, report)
            return self.reply(405, {"error":"不支持的方法"})
        except Busy as e:
            return self.reply(409, {"error":str(e)})
        except (ValueError, RuntimeError) as e:
            return self.reply(400, {"error":str(e)})
        except (KeyError, FileNotFoundError):
            return self.reply(404, {"error":"任务或产物不存在"})

    do_GET = do_POST = do_HEAD = respond


def serve():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=Path.home()/".at01")
    parser.add_argument("--port",type=int,default=8710)
    parser.add_argument("--device",default="qa-phone")
    parser.add_argument("--flow",type=Path,action="append",required=True)
    args = parser.parse_args()
    require(re.fullmatch("[a-zA-Z0-9_-]{1,48}", args.device), "请输入设备别名")
    serial, details = identify()
    os.environ["ANDROID_SERIAL"] = serial
    os.environ["AT01_ADB"] = os.getenv("AT01_ADB","adb")
    s = Manager(args.root.resolve(), load(args.flow[0]), args.device, digest(serial.encode()),
                extra_flows=[load(path) for path in args.flow[1:]])
    httpd = ThreadingHTTPServer(("127.0.0.1",args.port),Handler)
    httpd.manager = s
    def shutdown(sig, frame):
        s.shutdown = True
        if s.active:
            s.stop(s.active)
        threading.Thread(target=httpd.shutdown,daemon=True).start()
    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    print(f"Android Test Workbench · http://127.0.0.1:{args.port} · {BUILD}", flush=True)
    try:
        httpd.serve_forever(.2)
    finally:
        httpd.server_close()
        if s.active:
            s.stop(s.active)
        while s.active:
            time.sleep(.1)
        s.lease.close()


if __name__ == "__main__":
    serve()
