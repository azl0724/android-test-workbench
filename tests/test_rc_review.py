"""Offline formal entry: real signal delivery and an owned loopback WebDriver peer."""
import json
import os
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
        code, normal, source = self.entry(Fault)
        self.assertEqual(code,1)
        interrupt = True
        code, partial, _ = self.entry(Fault)
        self.assertEqual(code,2)
        self.assertEqual([i["id"] for i in partial["issues"]],[normal["issues"][0]["id"]])
        self.assertTrue(any(r["label"]=="Catalog" and r["status"]=="skipped"
                            for r in partial["exploration"]["coverage"]))
        for interrupt, expected in [(True,1), (False,2)]:
            args = cli.parser().parse_args(["retest","--report",str(source/"report.json"),
                "--issue",normal["issues"][0]["id"],"--repeats","2","--output",str(self.root),"--html-report"])
            rc, folder = cli.execute(args, Fault)
            d = json.loads((folder/"report.json").read_text())
            self.assertEqual(rc, 2 if interrupt else 1)
            self.assertEqual(d["issues"][0]["id"],normal["issues"][0]["id"])
            self.assertEqual(d["issues"][0]["failures"],expected)
            self.assertEqual(d["exploration"]["limits"]["repeats"],2)
            self.assertEqual(d["exploration"]["summary"]["attempts"],expected)
            attempts = d["exploration"]["coverage"][0]["attempts"]
            self.assertEqual([a["attempt"] for a in attempts],list(range(1,expected+1)))
            self.assertIn("共记录 1 个问题",(folder/"issues.md").read_text())

    def test_retest_interrupt_during_evidence_preserves_observed_fault(self):
        class Fault(HostDevice):
            count = 0
            def restart(self):
                super().restart()
                self.count += 1
            def exit_events(self):
                return ([dict(key=str(self.count), kind="process_crash", detail="fixture")]
                        if self.count else [])
            def screenshot(self):
                captures.append(self.count)
                if self.count == interrupt_at:
                    signal.raise_signal(signal.SIGINT)
                return super().screenshot()

        interrupt_at, captures = None, []
        rc, data, source = self.entry(Fault)
        self.assertEqual(rc, 1)
        issue = data["issues"][0]["id"]
        for interrupt_at, count, expected_rc in [(1, 1, 2), (2, 2, 2), (None, 2, 1)]:
            captures.clear()
            args = cli.parser().parse_args(["retest", "--report", str(source/"report.json"),
                "--issue", issue, "--repeats", "2", "--output", str(self.root), "--html-report"])
            rc, folder = cli.execute(args, Fault)
            result = json.loads((folder/"report.json").read_text())
            self.assertEqual((rc, captures), (expected_rc, list(range(1, count + 1))))
            self.assertEqual([(i["id"], i["failures"]) for i in result["issues"]], [(issue, count)])
            attempts = result["exploration"]["coverage"][0]["attempts"]
            self.assertEqual([a["attempt"] for a in attempts], captures)
            self.assertEqual("KeyboardInterrupt" in result["errors"], interrupt_at is not None)
            if interrupt_at is not None:
                xml, = attempts[-1]["evidence"]
                self.assertTrue(xml.endswith(".xml"))
                self.assertTrue((folder / xml).is_file())
                self.assertIn(xml, result["issues"][0]["evidence"])
                self.assertEqual({path.relative_to(folder).as_posix() for path in
                                  (folder / "evidence").glob("*.xml")},
                                 {ref for attempt in attempts for ref in attempt["evidence"]
                                  if ref.endswith(".xml")})

    def test_second_retest_ack_before_destination_interrupt(self):
        interrupt = False
        class Fault(HostDevice):
            number = 0
            def restart(self):
                self.number += 1
                super().restart()
            tap_dispatched = AndroidDevice.tap_dispatched
            def _one(self, query):
                return "fixture-element"
            def _require_target(self):
                pass
            def _request(self, method, path, body):
                self_test.assertEqual((method, path, body), ("POST", "/element/fixture-element/click", {}))
                clicks.append(self.number)
                self.tap({"text":"Help"})
            def source(self):
                if self.page == "help":
                    if interrupt and self.number == 2:
                        signal.raise_signal(signal.SIGINT)
                    return tree("Error", ("Close", {"resource-id":"android:id/aerr_close"}),
                                package="android")
                return super().source()
        self_test = self
        clicks = []
        rc, normal, source = self.entry(Fault)
        issue = normal["issues"][0]["id"]
        self.assertEqual(rc, 1)
        for interrupt in (False, True):
            clicks.clear()
            args = cli.parser().parse_args(["retest", "--report", str(source/"report.json"),
                "--issue", issue, "--repeats", "2", "--output", str(self.root)])
            rc, folder = cli.execute(args, Fault)
            data = json.loads((folder/"report.json").read_text())
            self.assertEqual(rc, 2 if interrupt else 1)
            self.assertEqual(clicks, [1, 2])
            self.assertEqual(data["issues"][0]["failures"], 1 if interrupt else 2)
            self.assertEqual([(r["attempt"], r["dispatch_state"]) for r in data["replay_steps"]],
                             [(1,"acknowledged"), (2,"acknowledged")])
            if interrupt:
                self.assertIsNone(data["replay_steps"][-1]["observed_page"])
            self.assertIn("acknowledged", (folder/"coverage.md").read_text())

    def test_scroll_lookup_interrupt_precedes_gesture_in_both_modes(self):
        class Peer(Fixture):
            metadata = {}
            scroll_dispatched = AndroidDevice.scroll_dispatched
            scroll = AndroidDevice.scroll
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def _one(self, query):
                lookups.append(query)
                signal.raise_signal(signal.SIGINT)
            def _mobile(self, *args, **kwargs):
                gestures.append(args)
        for options in ([], ["--page-evidence"]):
            lookups, gestures = [], []
            peer = Peer({"home":tree("Library", scroll=True)}, {})
            rc, report, _ = self.entry(lambda *a, **kw: peer, *options)
            self.assertEqual(rc, 2)
            self.assertEqual((len(lookups), len(gestures)), (1, 0))
            interrupted = [r for r in report["exploration"]["coverage"] if "dispatch_state" in r]
            self.assertEqual([r["dispatch_state"] for r in interrupted], ["not_sent"])

    def test_sigint_keeps_current_entry_and_distinguishes_lookup_from_ack(self):
        class Peer(Fixture):
            metadata = {}
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def tap_observed(self, selector, validate, session, dispatch):
                validate(self.source())
                if stage=="lookup": signal.raise_signal(signal.SIGINT)
                dispatch(lambda:self.tap(selector))
            def source(self):
                if self.page=="detail": signal.raise_signal(signal.SIGINT)
                return super().source()
        for stage, expected in [("lookup","not_sent"), ("after_ack","acknowledged")]:
            peer = Peer({"home":tree("Menu",("Help",{}),("Catalog",{})), "detail":tree("Details")},
                        {("home","Help"):"detail"})
            rc,d,_=self.entry(lambda *a,**kw:peer,"--page-evidence")
            self.assertEqual(rc,2)
            rows={r["label"]:r for r in d["exploration"]["coverage"]}
            self.assertEqual(rows["Help"]["dispatch_state"],expected)
            self.assertEqual(rows["Catalog"]["status"],"skipped")
            self.assertEqual(peer.calls.count("Help"),int(stage=="after_ack"))
            self.assertEqual(len(d["navigation_dispatches"]),1+int(stage=="after_ack"))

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
                    self.server.session_active = True
                    if scenario == "lost": return
                    value = {"sessionId":"host-only"}
                if self.command == "DELETE":
                    if scenario == "interrupt_delete":
                        os.kill(os.getpid(),signal.SIGINT)
                        release.wait(3)
                        return
                    if scenario == "timeout":
                        release.wait(3)
                        return
                    if scenario == "invalid": value = {"unconfirmed":True}
                    if scenario == "healthy": self.server.session_active = False
                data = json.dumps({"value":value}).encode()
                self.send_response(202 if scenario=="accepted" and self.command=="DELETE" else 200)
                self.end_headers(); self.wfile.write(data)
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
            for scenario in ("lost","invalid","accepted","timeout","interrupt_delete","healthy","missing","refused"):
                with self.subTest(scenario=scenario):
                    events.clear()
                    release.clear()
                    server.session_active = False
                    if scenario == "refused":  # final case: our listener has actually closed
                        server.shutdown()
                        server.server_close()
                    replies = ["fixture device",PKG+"/.Main","versionName=1","14","Fixture"]
                    with patch("workbench.android.adb",side_effect=(
                            FileNotFoundError(2,"missing","adb") if scenario=="missing" else replies)):
                        code,d,folder = self.entry(Device)
                    release.set()
                    html=(folder/"report.html").read_text()
                    self.assertEqual(code,0 if scenario=="healthy" else 2)
                    self.assertEqual(server.session_active,scenario not in ("missing","refused","healthy"))
                    self.assertEqual([m for m,_ in events],[] if scenario in ("missing","refused") else
                                     ["POST"] if scenario=="lost" else ["POST","DELETE"])
                    if scenario=="lost":
                        self.assertNotIn("retry_recipe",d)
                        self.assertIn("原会话待核实",html)
                        self.assertNotIn("--report-retry",html)
                    elif scenario in ("missing","refused"):
                        if scenario=="refused":
                            self.assertEqual((d["session_creation"],d["connection_failure_stage"]),
                                             ("not_sent","tcp_connect"))
                        self.assertIn("retry_recipe",d)
                        self.assertIn("--report-retry",html)
                    else:
                        status={"invalid":"delete_invalid_receipt","accepted":"delete_http_202",
                                "interrupt_delete":"delete_interrupted_KeyboardInterrupt","timeout":"delete_timeout",
                                "healthy":"delete_acknowledged"}[scenario]
                        self.assertEqual(d["session_cleanup"],status)
                        if scenario=="interrupt_delete":
                            self.assertEqual(d["errors"],["KeyboardInterrupt",status])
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
