import contextlib
import io
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
import threading
import unittest
from unittest.mock import patch

from smoke_settings import api
from workbench.cli import parser


class PortTests(unittest.TestCase):
    def test_cli_contract(self):
        for cmd in (['run','--package','demo.app'], ['retest','--report','r','--issue','i']):
            self.assertEqual(parser().parse_args(cmd).appium_port,4723)
            self.assertEqual(parser().parse_args(cmd+['--appium-port','49152']).appium_port,49152)
            for value in ('0','65536','http://example.org'):
                with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                    parser().parse_args(cmd+['--appium-port',value])

    def test_actual_loopback_requests_and_no_redirect(self):
        received=[]
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                received.append(self.path)
                if self.path=='/redirect':
                    self.send_response(302)
                    self.send_header('Location','/unexpected')
                else:
                    self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"value":true}')
            def log_message(self,*args):
                pass
        with HTTPServer(('127.0.0.1',0),Handler) as server:
            worker=threading.Thread(target=server.serve_forever,daemon=True)
            worker.start()
            try:
                with patch.dict(os.environ,{'http_proxy':'http://127.0.0.1:1','no_proxy':''}):
                    self.assertTrue(api('GET','/status',port=server.server_port))
                    with self.assertRaisesRegex(RuntimeError,'302|redirect|true'):
                        api('GET','/redirect',port=server.server_port)
            finally:
                server.shutdown()
                worker.join()
        self.assertEqual(received,['/status','/redirect'])
