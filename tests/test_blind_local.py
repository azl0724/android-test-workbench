"""Real daemon and subprocess with local fake W3C/adb, never a device result."""
import http.client
import json
import os
import sys
import tempfile
import time
import threading
import unittest
import uuid
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

if os.name == 'nt':
    raise unittest.SkipTest('macOS host only')

from workbench.blind import service
from workbench.blind.device import W3C
from workbench.blind.common import read
from workbench.blind.verify import verify

PKG='com.example.demo'


class Fake(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def dispatch(self):
        state=self.server
        p=self.path
        req=json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))) or '{}')
        value=None
        if p=='/status':
            value={'ready':True}
        elif p=='/session':
            state.page=0
            state.caps=req['capabilities']['alwaysMatch']
            state.sessions+=1
            value={'sessionId':uuid.uuid4().hex}
        elif p.endswith('/source'):
            names=['Help','About','Delete']
            value=(f'<hierarchy><node package="{PKG}" enabled="true" clickable="true" '
                   f'text="{names[state.page]}" class="Button"/></hierarchy>')
        elif p.endswith('/screenshot'):
            value='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR4nGNg+A8AAQIBAEK+vGgAAAAASUVORK5CYII='
        elif p.endswith('/current_package'):
            value=PKG
        elif p.endswith('/elements'):
            value=[{W3C:'demo'}]
        elif p.endswith('/click'):
            state.page+=1
        elif p.endswith('/execute/sync'):
            state.page=0
        elif self.command=='DELETE':
            state.closed+=1
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({'value':value}).encode())

    do_GET=do_POST=do_DELETE=dispatch


class Contract(unittest.TestCase):
    def server(self,handler):
        s=ThreadingHTTPServer(('127.0.0.1',0),handler)
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        threading.Thread(target=s.serve_forever,args=(.05,),daemon=True).start()
        return s

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        adb=self.root/'mock'
        adb.write_text("""#!/bin/sh
case "$*" in
  'devices -l') echo 'test device';;
  *ro.product.model) echo Device;;
  *ro.build.version.sdk) echo 33;;
  *dumpsys*) echo 'versionName=1.0 versionCode=100';;
  *resolve-activity*) echo com.example.demo/.Start;;
  *) exit 1;;
esac
""")
        adb.chmod(0o700)
        self.phone=self.server(Fake)
        self.phone.sessions=self.phone.closed=0
        env=patch.dict(os.environ,ANDROID_SERIAL='test',AT01_MODEL='Device',
                       AT01_ADB=str(adb),AT01_APPIUM_PORT=str(self.phone.server_port))
        env.start()
        self.addCleanup(env.stop)
        self.web=self.server(service.Handler)
        self.web.manager=service.Manager(self.root,'test','b'*40)
        self.addCleanup(self.web.manager.lease.close)

    def api(self,tail='',body=None,status=200):
        c=http.client.HTTPConnection('127.0.0.1',self.web.server_port,timeout=10)
        try:
            c.request('GET' if body is None else 'POST','/api/tasks'+tail,
                      json.dumps(body) if body is not None else None, {'Content-Type':'application/json'})
            r=c.getresponse()
            data=r.read()
            self.assertEqual(r.status,status,data[:200])
            return json.loads(data)
        finally:
            c.close()

    def test_http_process_artifacts(self):
        body={'device':'test','package':PKG}
        k=self.api('',body,202)['id']
        self.api('',body,409)
        deadline=time.monotonic()+55
        while self.web.manager.active and time.monotonic()<deadline:
            time.sleep(.25)
        path=self.web.manager.root/k
        t=self.api('/'+k)
        self.assertEqual(t['status'],'completed',(t.get('error'),(path/'worker.log').read_text(),t.get('summary')))
        self.assertTrue(verify(path)['minimum_met'])
        self.assertEqual((self.phone.sessions,self.phone.closed),(2,2))
        self.assertNotIn('appium:skipServerInstallation',self.phone.caps)
        self.assertIs(self.phone.caps['appium:autoGrantPermissions'],False)
        self.assertIs(self.phone.caps['appium:noReset'],True)
        self.assertEqual(read(path/'inputs.json')['denied'],[])
        self.assertEqual(t['summary']['passed'],2)
        self.assertEqual(t['summary']['uncovered'],1)
        k2=self.api('/'+k+'/retest',{},202)['id']
        self.api('/'+k2+'/stop',{},200)
        while self.web.manager.active and time.monotonic()<deadline:
            time.sleep(.2)
        self.assertEqual(self.api('/'+k2)['status'],'stopped')
