"""Offline formal entry: real signal delivery and an owned loopback WebDriver peer."""
import json
from pathlib import Path
import signal
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
import unittest
from unittest.mock import patch
from urllib.request import OpenerDirector

from test_explore import PKG, tree
from test_html_review import HostDevice
from test_page_evidence import Fixture
from workbench import cli
from workbench.android import AndroidDevice
from smoke_settings import api


class Review(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(tmp)

    def entry(self, factory, *extra):
        args = cli.parser().parse_args(["run","--package",PKG,"--output",str(self.root),
                                        "--html-report",*extra])
        code, folder = cli.execute(args, factory)
        return code, json.loads((folder/"report.json").read_text()), folder

    def test_sigint_after_registered_fault(self):
        class Fault(HostDevice):
            def __init__(self,*args,**kwargs):
                super().__init__(*args,**kwargs)
                self.pages["home"] = tree("Home",("Help",{}),("Catalog",{}))
                self.pages["help"] = tree("Error", ("Close",{"resource-id":"android:id/aerr_close"}),
                                          package="android")
                self.edges["home","Catalog"] = "good"
                self.pages["good"] = tree("Good")
            def restart(self):
                if self.calls and interrupt:
                    signal.raise_signal(signal.SIGINT)
                super().restart()
        interrupt = False
        code, normal, _ = self.entry(Fault)
        self.assertEqual(code,1)
        interrupt = True
        code, partial, _ = self.entry(Fault)
        self.assertEqual(code,2)
        self.assertEqual([i["id"] for i in partial["issues"]],[normal["issues"][0]["id"]])
        self.assertTrue(any(r["label"]=="Catalog" and r["status"]=="skipped"
                            for r in partial["exploration"]["coverage"]))

    def test_sigint_after_second_structure(self):
        class Interrupted(Fixture):
            metadata = {}
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def copy_owned_window_png(self,*args):
                if self.page == "detail": signal.raise_signal(signal.SIGINT)
                raise ValueError("window unavailable")
        peer = Interrupted({"home":tree("Menu",("Catalog",{})), "detail":tree("Catalog",("Home",{}))},
                           {("home","Catalog"):"detail"})
        code,data,folder = self.entry(lambda *a,**kw:peer,"--page-evidence")
        self.assertEqual(code,2)
        self.assertEqual({p["id"] for p in data["exploration"]["pages"]},
                         {r["target"] for r in data["page_evidence"]})
        self.assertEqual(len(list((folder/"evidence").glob("*.xml"))),2)
        self.assertIn("发现 2 个页面状态",(folder/"coverage.md").read_text())
        self.assertEqual(peer.calls,["restart","Catalog"])

    def test_session_protocol(self):
        events = []
        release = Event()
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def handle_request(self):
                self.rfile.read(int(self.headers.get("Content-Length",0)))
                events.append((self.command,self.path))
                value = None
                if self.path == "/session":
                    if scenario == "lost": return
                    value = {"sessionId":"host-only"}
                if self.command == "DELETE":
                    if scenario == "timeout":
                        release.wait(3)
                        return
                    if scenario == "invalid": value = {"unconfirmed":True}
                data = json.dumps({"value":value}).encode()
                self.send_response(200); self.end_headers(); self.wfile.write(data)
            do_POST = do_DELETE = handle_request
        class Device(AndroidDevice):
            def __init__(self,*args,**kw):
                super().__init__(*args,**kw)
                self._api = lambda *a: api(*a,port=server.server_port)
            def restart(self):
                if scenario == "timeout": signal.raise_signal(signal.SIGINT)
            def source(self): return tree("Home")
            def exit_events(self): return []
        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1",0),Handler))
        thread = Thread(target=server.serve_forever,daemon=True); thread.start()
        self.addCleanup(server.shutdown)
        original = OpenerDirector.open
        with patch.object(OpenerDirector,"open",lambda self,req,**kw:original(self,req,timeout=.4)):
            for scenario in ("lost","invalid","timeout","healthy","missing"):
                with self.subTest(scenario=scenario):
                    events.clear()
                    replies = ["fixture device",PKG+"/.Main","versionName=1","14","Fixture"]
                    with patch("workbench.android.adb",side_effect=(
                            FileNotFoundError(2,"missing","adb") if scenario=="missing" else replies)):
                        code,d,folder = self.entry(Device)
                    if scenario=="timeout": release.set()
                    html=(folder/"report.html").read_text()
                    self.assertEqual(code,0 if scenario=="healthy" else 2)
                    self.assertEqual([m for m,_ in events],[] if scenario=="missing" else
                                     ["POST"] if scenario=="lost" else ["POST","DELETE"])
                    if scenario=="lost":
                        self.assertNotIn("retry_recipe",d)
                        self.assertIn("原会话待核实",html)
                        self.assertNotIn("--report-retry",html)
                    elif scenario=="missing":
                        self.assertIn("retry_recipe",d)
                        self.assertIn("--report-retry",html)
                    else:
                        status={"invalid":"delete_invalid_receipt","timeout":"delete_timeout",
                                "healthy":"delete_acknowledged"}[scenario]
                        self.assertEqual(d["session_cleanup"],status)
                        if scenario=="timeout":
                            self.assertEqual(d["errors"],["KeyboardInterrupt",status])
                            self.assertIn(status,html)
                            self.assertIn("KeyboardInterrupt",html)

    def test_old_python_namespaces(self):
        archive=self.root/"base.json"
        archive.write_text(json.dumps(dict(schema=1,package=PKG,issues=[dict(
            id="UI-0123456789ab",kind="app_error",path=[],package=PKG)])))
        for argv in (["run","--package",PKG],["retest","--report",str(archive),"--issue","UI-0123456789ab"]):
            args=cli.parser().parse_args([*argv,"--output",str(self.root)])
            for key in ("appium_port","html_report","expected_package","page_evidence","report_retry"):
                vars(args).pop(key,None)
            for fail in (False,True):
                calls=[]
                def factory(package,serial):
                    calls.append(package)
                    if fail: raise FileNotFoundError(2,"missing","adb")
                    return HostDevice(package)
                code,folder=cli.execute(args,factory)
                self.assertEqual(calls,[PKG])
                data=json.loads((folder/"report.json").read_text())
                if fail:
                    self.assertEqual(code,2)
                    self.assertIn("retry_recipe",data)
                else:
                    self.assertFalse(data["errors"])
