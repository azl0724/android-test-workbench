"""Offline HTTP/subprocess contract checks. No hardware, never an acceptance record."""
import base64
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

if os.name == "nt":
    raise unittest.SkipTest("The local service uses a POSIX lease")

from workbench.at01 import service
from workbench.at01.phone import PACKAGE, W3C, digest, dump

ROOT = Path(__file__).resolve().parents[1]
FLOW = dict(id="flow-01", package=PACKAGE, app_version="4.1.0",
            home={"text":"HOME"}, entry={"text":"ENTRY"}, picker={"text":"LIST"},
            inventory={"text":"EMPTY"}, known_app={"text":"TEST"}, inventory_nonempty=True)


class DeviceProtocol(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def run_request(self):
        path = self.path
        state = self.server
        state.paths.append((self.command,path))
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if path == "/status":
            value = {"ready": True}
        elif path == "/session":
            state.home = True
            value = {"sessionId":uuid.uuid4().hex}
        elif path.endswith("/source"):
            if getattr(state,"delay",False):
                threading.Event().wait(.15)
            labels = ["HOME","ENTRY","EMPTY"] if state.home else ["LIST","TEST"]
            nodes = "".join(f'<node text="{label}" package="{PACKAGE}" enabled="true" clickable="true"/>' for label in labels)
            if not state.home and getattr(state, "prompt", False):
                nodes = "".join(f'<node package="{PACKAGE}" resource-id="{PACKAGE}:id/{rid}" enabled="true"'
                                f' clickable="true" text="{name}"/>' for rid,name in
                                [("heading","获取已安装的应用程序"),("tv_btn_ok","同意"),("tv_btn_no","不同意")])
            value = "<hierarchy>\r\n" + nodes + "\r\n</hierarchy>"
        elif path.endswith("/screenshot"):
            value = base64.b64encode(b"\x89PNG\r\n\x1a\nfixtureIEND").decode()
        elif path.endswith("/current_package"):
            value = PACKAGE
        elif path.endswith("/elements"):
            value = [{W3C:"fixture"}]
        elif path.endswith("/click"):
            state.home = False
            value = None
        elif path.endswith(("/back","/execute/sync")):
            state.home = True
            value = None
        elif self.command == "DELETE":
            value = None
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"value":value}).encode())

    do_GET = do_POST = do_DELETE = run_request


class Contract(unittest.TestCase):
    def start_server(self, handler):
        server = ThreadingHTTPServer(("127.0.0.1",0),handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever,args=(.05,),daemon=True).start()
        return server

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        fake_adb = self.root / "adb"
        fake_adb.write_text("""#!/bin/sh
case "$*" in
 "devices -l") echo "fixture device" ;;
 *ro.product.model) echo Fixture ;;
 *ro.build.version.sdk) echo 34 ;;
 *dumpsys*) echo 'versionName=4.1.0 versionCode=763' ;;
 *resolve-activity*) echo 'com.pengyou.cloneapp/.SplashActivity' ;;
 *) exit 1 ;;
esac
""", encoding="utf-8")
        fake_adb.chmod(0o700)
        self.device = self.start_server(DeviceProtocol)
        self.device.paths = []
        self.device.home = True
        env = patch.dict(os.environ, ANDROID_SERIAL="fixture", AT01_MODEL="Fixture",
                         AT01_ADB=str(fake_adb), AT01_APPIUM_PORT=str(self.device.server_port))
        env.start()
        self.addCleanup(env.stop)
        self.identity = digest(b"fixture")
        self.mgr = service.Manager(self.root, FLOW, "fixture", self.identity)
        self.addCleanup(self.mgr.lease.close)
        self.web = self.start_server(service.Handler)
        self.web.manager = self.mgr

    def test_pair_runs_real_worker_process_and_publishes_two_reports_offline(self):
        result = subprocess.run([sys.executable, str(ROOT/"scripts/at01_pair.py"),
                                 "--device","fixture","--port",str(self.web.server_port),
                                 "--out",str(self.root/"result"),"--timeout","15"],
                                cwd=ROOT, timeout=40, text=True, capture_output=True)
        self.assertEqual(result.returncode,0,result.stdout + result.stderr)
        self.assertEqual(len(self.mgr.index), 2)
        for key in self.mgr.index:
            task = self.mgr.read(key)
            report = (self.root/key/"report.html").read_bytes()
            self.assertEqual(task["report_sha256"], digest(report))
            self.assertEqual(report.count(b"data:image/png;base64,"),12)
            self.assertEqual(report.count(b"<pre>"),12)
            self.assertEqual(report.count(b"data:application/xml;base64,"),12)
            self.assertIn(b"&#13;\n", report)
        self.assertEqual(sum(m == "DELETE" for m,p in self.device.paths),2)
        self.assertEqual(sum(p.endswith("/back") for m,p in self.device.paths),2)

    def test_experiment_client_interrupts_live_worker_and_reissues_after_stop_offline(self):
        self.device.delay = True
        result = subprocess.run([sys.executable, str(ROOT/"scripts/at01_experiments.py"),
                                 "--device","fixture","--port",str(self.web.server_port),
                                 "--out",str(self.root/"experiment"),"--timeout","20"],
                                cwd=ROOT, timeout=45, text=True, capture_output=True)
        self.assertEqual(result.returncode,0,result.stdout + result.stderr)
        self.assertEqual(len(self.mgr.index),2)
        stopped = self.mgr.read(self.mgr.index[-1])
        self.assertEqual([e["action"] for e in stopped["actions"]],["launch"])
        self.assertEqual(sum(m == "DELETE" for m,p in self.device.paths),2)

    def test_consent_precheck_never_accepts_the_prompt_or_claims_the_picker(self):
        self.device.prompt = True
        cfg = json.loads((service.HERE/"flow-01-prompt.json").read_text(encoding="utf-8"))
        self.mgr.flow = {**FLOW, **cfg, "home":FLOW["home"],"entry":FLOW["entry"],"inventory":FLOW["inventory"]}
        self.mgr.code = "AT-01-PRE"
        job = {"package":PACKAGE, "flow":"AT-01","device":"fixture"}
        with self.assertRaises(RuntimeError):
            self.mgr.new(job)
        result = subprocess.run([sys.executable, str(ROOT/"scripts/at01_pair.py"),"--precheck",
                                 "--device","fixture","--port",str(self.web.server_port),
                                 "--out",str(self.root/"precheck"),"--timeout","15"],
                                cwd=ROOT, timeout=38, text=True, capture_output=True)
        self.assertEqual(result.returncode,0,result.stdout + result.stderr)
        self.assertEqual(sum(p.endswith("/click") for m,p in self.device.paths),2)
        for key in self.mgr.index:
            t = self.mgr.read(key)
            self.assertEqual(t["flow"],"AT-01-PRE")
            self.assertEqual(t["steps"][3]["action"],"verify_prompt")
            self.assertTrue(any("未授权" in item for item in t["coverage"]["uncovered"]))

    def test_single_device_serves_both_flows_with_their_own_retest_snapshots(self):
        self.mgr.lease.close()
        menu = {**FLOW,"id":"flow-02","menu":{"text":"LIST"},"item":{"text":"TEST"}}
        new = service.Manager(self.root,FLOW,"fixture",self.identity,extra_flows=[menu])
        self.addCleanup(new.lease.close)
        self.mgr = self.web.manager = new
        for code in ("AT-02","AT-01"):
            key = new.new({"device":"fixture","package":PACKAGE,"flow":code})
            with self.assertRaises(service.Busy):
                new.new({"device":"fixture","package":PACKAGE,"flow":"AT-01"})
            self.wait_finish()
            copy = new.new({},parent=key)
            self.wait_finish()
            self.assertEqual(new.read(copy)["status"],"passed")
            self.assertEqual(new.read(copy)["flow"],code)
            self.assertEqual(new.read(copy)["flow_version"],new.read(key)["flow_version"])
            self.assertEqual(new.read(copy)["retest_of"],key)

    def test_menu_mode_never_counts_as_a_picker(self):
        self.mgr.flow = {**FLOW,"id":"flow-02","menu":{"text":"LIST"},"item":{"text":"TEST"}}
        self.mgr.code = "AT-02"
        self.device.delay = True
        for script in ("at01_experiments", "at01_pair"):
            result = subprocess.run([sys.executable, str(ROOT/("scripts/"+script+".py")), "--menu",
                                     "--device","fixture","--port",str(self.web.server_port),
                                     "--out",str(self.root/script),"--timeout","20"],
                                    cwd=ROOT, timeout=45,text=True,capture_output=True)
            self.assertEqual(result.returncode,0,result.stdout + result.stderr)
        self.assertEqual(len(self.mgr.index),4)
        tasks = [self.mgr.read(k) for k in reversed(self.mgr.index)]
        self.assertEqual([t["status"] for t in tasks],["stopped","failed","passed","passed"])
        self.assertEqual(tasks[-1]["retest_of"],tasks[-2]["id"])
        for t in tasks:
            self.assertEqual(t["flow"],"AT-02")
            self.assertTrue(any("AT-01" in s for s in t["coverage"]["uncovered"]))
            self.assertNotIn("known_app_visible",[s["action"] for s in t["steps"]])

    def test_page_and_history_follow_an_external_client(self):
        def fetch(method, path, body=None):
            c = http.client.HTTPConnection("127.0.0.1",self.web.server_port,timeout=3)
            try:
                c.request(method,path,json.dumps(body) if body is not None else None,{"Content-Type":"application/json"})
                r = c.getresponse()
                return r.status,r.getheader("X-Latest-Task"),r.read()
            finally:
                c.close()
        self.assertEqual(fetch("HEAD","/")[:2],(200,""))
        self.device.delay = True
        job = {"package":PACKAGE, "flow":"AT-01","device":"fixture"}
        status, _, data = fetch("POST","/api/tasks",job)
        self.assertEqual(status,202)
        key = json.loads(data)["id"]
        self.assertEqual(fetch("POST","/api/tasks",job)[0],409)
        self.assertEqual(fetch("HEAD","/")[:2],(200,key))
        self.assertIn(key.encode(),fetch("GET","/")[2])
        self.assertEqual(fetch("GET","/api/tasks/"+key+"/report.html")[0],409)
        self.assertEqual(fetch("POST","/api/tasks/"+key+"/stop",{})[0],202)
        self.wait_finish()
        self.assertEqual(fetch("GET","/api/tasks/"+key+"/report.html")[0],200)
        self.assertEqual(json.loads(fetch("GET","/api/tasks/"+key)[2])["status"],"stopped")

    def test_overlap_rejected_worker_killed_and_service_can_restart(self):
        job = {"package":PACKAGE, "flow":"AT-01","device":"fixture"}
        self.mgr.grace = .18
        child = subprocess.Popen([sys.executable, "-c","import time;time.sleep(20)"])
        self.addCleanup(lambda: child.poll() is None and child.kill())
        with patch.object(service.subprocess,"Popen",return_value=child):
            key = self.mgr.new(job)
        with self.assertRaisesRegex(service.Busy, "设备被占用"):
            self.mgr.new(job)
        with patch.object(child, "send_signal") as stop_signal:
            self.mgr.stop(key)
            stop_signal.assert_called_once()
        self.wait_finish()
        stopped = self.mgr.read(key)
        self.assertTrue(stopped["forced_kill"])
        self.assertEqual(stopped["status"],"stopped")
        self.assertTrue((self.root/key/"report.html").exists())
        bad = self.mgr.new({**job,"experiment":"wrong_assertion"})
        self.wait_finish()
        t = self.mgr.read(bad)
        self.assertEqual(t["status"], "failed")
        self.assertEqual(t["steps"][-1]["assertions"][-1]["passed"],False)
        self.assertEqual(t["cleanup"], "confirmed")
        self.assertFalse(any(p.endswith("/back") for m,p in self.device.paths))
        t.update(status="running")
        dump(self.root/bad/"task.json", t)
        self.mgr.lease.close()
        replacement = service.Manager(self.root, FLOW, "fixture", self.identity)
        self.addCleanup(replacement.lease.close)
        self.assertEqual(replacement.read(bad)["status"],"failed")
        self.assertIsNone(replacement.active)
        self.assertIn("重启",replacement.read(bad)["error"])

    def wait_finish(self):
        for _ in range(160):
            if not self.mgr.active:
                return
            threading.Event().wait(.05)
        self.fail("worker still active")
