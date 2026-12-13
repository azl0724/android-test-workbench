import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from workbench.driver_errors import Halt
from workbench.ui_http import DeadlineHTTP


class Sink:
    """Explicit in-memory protocol sink; not a persistence/rebuild proof."""
    def __init__(self, delay=0): self.events=[]; self.delay=delay
    def append(self, kind, **data):
        self.events.append((kind,data))
        if kind=='intent':time.sleep(self.delay)


class BoundaryTests(unittest.TestCase):
    def test_selected_identity_shares_request_deadline(self):
        from contextlib import contextmanager
        from unittest.mock import patch
        import socket, struct, tempfile
        from workbench import run_resource as rr
        from workbench.device_lease import DeviceLease
        from workbench.run_provider_channel import RunProviderChannel
        from workbench.guest_baseline import ServiceGeneration
        from workbench.run_helper_builds import Measurement, _BUILDS
        for seconds in (.04,.55):
            with self.subTest(seconds=seconds), tempfile.TemporaryDirectory() as root, DeviceLease('fixture',root) as lease:
                a,b=socket.socketpair()
                selected,peer=socket.socketpair()
                end=time.monotonic()+4
                limits=[]
                def identity(deadline=end):
                    if not active:return
                    limits.append(deadline)
                    threading.Event().wait(min(.14,max(0,deadline-time.monotonic())))
                    if time.monotonic()>=deadline:raise TimeoutError()
                @contextmanager
                def selection(*args):
                    yield selected,dict(reply='OKAY',transport_id=7),identity,identity
                active=False
                channel=RunProviderChannel(a)
                with a,b,selected,peer,patch.object(rr,'retained_selection',selection),patch.object(
                        rr,'observe_builds',return_value=Measurement(_BUILDS,ServiceGeneration(),end)):
                    for seq,op in enumerate(['bind','check','check']+(['check'] if seconds>.1 else [])+['unbind'],1):
                        raw=json.dumps([seq,op,True]).encode()
                        b.sendall(struct.pack('!I',len(raw))+raw)
                    with rr._selected_scope('fixture',lease,channel,lambda:None,end) as (check,_):
                        active=True
                        c=self.client(Sink(),seconds)
                        c.resource_guard=check
                        start=time.monotonic()
                        if seconds<.1:
                            with self.assertRaisesRegex(Halt,'driver_run_provider_deadline'):
                                c.request('GET','/status')
                            self.assertLess(time.monotonic()-start,.12)
                            self.assertEqual(self.received,[])
                            self.assertFalse(c.may_have_sent)
                            self.assertEqual(limits,[c.deadline])
                        else:
                            self.assertEqual(c.request('GET','/status'),{'value':None})
                            self.assertEqual(limits,[c.deadline,c.deadline])
                            self.assertEqual(self.received,['/status'])
                        active=False

    def test_resource_guard_revoked_before_wire(self):
        c=self.client(Sink(),2)
        def revoke(end):raise ValueError('driver_run_lease_changed')
        c.resource_guard=revoke
        with self.assertRaises(Halt):c.request('POST','/session',{},category='recovery')
        self.assertFalse(c.may_have_sent);self.assertEqual(self.received,[])

    def test_shorter_binding_deadline_bounds_response(self):
        self.delay=.3
        client=self.client(Sink(),3)
        client.resource_guard=lambda end:time.monotonic()+.06
        start=time.monotonic()
        with self.assertRaises(Halt):client.request('GET','/status')
        self.assertLess(time.monotonic()-start,.22)
        self.assertEqual(self.received,['/status'])
        self.assertTrue(client.quarantined)
    def setUp(self):
        self.received=[]; self.delay=0; test=self
        class Handler(BaseHTTPRequestHandler):
            def do_DELETE(self):
                test.correlation=self.headers.get('X-Workbench-Cleanup')
                self.do_GET()
            def do_GET(self):
                test.received.append(self.path);time.sleep(test.delay)
                payload=b'{"value":null}'
                self.send_response(200);self.send_header('Content-Length',str(len(payload)));self.end_headers()
                try:self.wfile.write(payload)
                except (BrokenPipeError,ConnectionResetError):pass
            def log_message(self,*args):pass
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,kwargs={'poll_interval':.01},daemon=True)
        self.thread.start();self.addCleanup(self.server.server_close);self.addCleanup(self.server.shutdown)
    def client(self, sink, seconds):
        client=DeadlineHTTP('http://127.0.0.1:'+str(self.server.server_port),sink,seconds,10)
        self.addCleanup(client.close);return client
    def test_completed_request_records_terminal(self):
        sink=Sink();c=self.client(sink,2)
        self.assertEqual(c.request('GET','/status'),{'value':None})
        self.assertEqual(self.received,['/status'])
        self.assertEqual(sink.events[-1][1]['status'],'completed')
    def test_intent_delay_crosses_final_send_deadline(self):
        sink=Sink(.12);c=self.client(sink,.05)
        with self.assertRaises(Halt):c.request('GET','/status')
        self.assertEqual(self.received,[])
        self.assertEqual(c.used,1)
        self.assertEqual(sink.events[-1][1]['status'],'not_sent_deadline')

    def test_cleanup_exchange_matches_only_this_completed_wire_delete(self):
        sink=Sink();c=self.client(sink,2)
        self.assertIsNone(c.cleanup_exchange)
        for n in (1,2):
            prev=c.cleanup_exchange
            c.request('DELETE','/session/test',category='cleanup',cleanup=True)
            self.assertRegex(self.correlation,'^[0-9a-f]{32}$')
            self.assertEqual(c.cleanup_exchange,('/session/test',self.correlation,'http-'+str(n),200))
            if prev:self.assertNotEqual(prev[1],self.correlation)
    def test_late_response_remains_unknown(self):
        self.delay=.12;sink=Sink();c=self.client(sink,.05)
        with self.assertRaises(Halt):c.request('GET','/status')
        self.assertEqual(self.received,['/status'])
        self.assertEqual(sink.events[-1][1]['status'],'execution_unknown')
        self.assertTrue(c.quarantined)
