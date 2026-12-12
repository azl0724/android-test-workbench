"""Synthetic station and loopback WebDriver peer. Never installed by Workbench."""
import hashlib
from contextlib import nullcontext
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from workbench.run_helper_builds import _BUILDS
from workbench.guest_baseline import ServiceGeneration
from workbench.ui_elements import ELEMENT, FIELDS
from helper_terminal_fixture import owned_end


class Station:
    resource=hashlib.sha256(b'synthetic').hexdigest()
    grant='fixture-grant'

    def __init__(self,mode):
        self.mode=mode
        self.events=[]
        self.requests=[]
        self.generation=ServiceGeneration()

    def reserve(self,lease,end):
        assert lease.acquired and lease.key==self.resource
        self.key=lease.verification_key
        self.events.append('reserve')
        return self

    def ready(self,end):
        return True

    def bind(self,endpoint,sock,tid,end):
        self.endpoint=endpoint
        self.events.append('bind')
        return sock.getpeername()==endpoint.address and tid==7

    def current(self,endpoint,tid,end):
        return endpoint is self.endpoint and tid==7

    def installed(self,end):
        self.events.append('installed')
        rows={b.package:dict(version_code=b.version,installed_apk_sha256s=[b.sha256],
                            signer_sha256=b.artifact_signer,authorization_ref=self.grant) for b in _BUILDS}
        if self.mode=='drift' and self.events.count('installed')==2:
            rows[_BUILDS[0].package]['signer_sha256']='0'*64
        return rows

    def measured_batch(self,challenge,end):
        rows=self.installed(end)
        grants={name:row.pop('authorization_ref') for name,row in rows.items()}
        self.watch=challenge
        return dict(challenge=challenge,components=rows),grants

    def observe(self,op,end):
        self.events.append(op)
        session=getattr(self,'observed_session','/session/fixture')
        receipt=owned_end(None,None,session)
        receipt.update(binding=[self.key,self.url,session],creation_nonce=self.creation)
        for row in receipt['events'][:4]:
            row[2]=self.key
        if op=='started':
            receipt['events']=receipt['events'][:6]
            if self.mode=='stale':receipt['creation_nonce']='old'
        else:
            for row in receipt['events'][6:8]:row[2]=self.deletion
            if self.mode=='lost_exit':del receipt['events'][8]
        return receipt

    def unbind(self,end):
        self.events.append('unbind')
        return True

    def release(self,end):
        self.events.append('release')
        return self.mode!='denied'

    def revoke(self):
        self.generation.revoke()
        self.events.append('revoked')
        return True


def serve_fixture(station,stack, nested=None,foreground=None):
    class Peer(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def respond(self,value):
            station.requests.append((self.command,self.path))
            wire=json.dumps({'value':value}).encode()
            self.send_response(200)
            self.send_header('Content-Length',str(len(wire)))
            self.end_headers()
            self.wfile.write(wire)
        def do_POST(self):
            body=json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))) or b'{}')
            if self.path=='/session':
                caps=body['capabilities']['alwaysMatch']
                assert (caps['appium:remoteAdbHost'],caps['appium:adbPort'])==station.endpoint.address
                station.creation=self.headers['X-Workbench-Create']
                if nested:nested('POST')
                return self.respond({'sessionId':'fixture'})
            if self.path.endswith('/elements'):
                row={ELEMENT:'home',**{'attribute/'+field:'' for field in FIELDS}}
                row.update({'attribute/package':'com.pengyou.cloneapp','attribute/content-desc':'home',
                            'attribute/displayed':True,'attribute/enabled':True})
                return self.respond([row])
            self.respond(True if self.path.endswith('/terminate_app') else None)
        def do_GET(self):
            assert self.path.endswith('/current_package')
            if foreground:foreground(self)
            self.respond('com.pengyou.cloneapp')
        def do_DELETE(self):
            station.deletion=self.headers['X-Workbench-Cleanup']
            if nested:nested('DELETE')
            self.respond(None)
    server=ThreadingHTTPServer(('127.0.0.1',0),Peer)
    station.url='http://127.0.0.1:'+str(server.server_port)
    worker=threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.01},daemon=True)
    worker.start()
    stack.callback(worker.join,1)
    stack.callback(server.server_close)
    stack.callback(server.shutdown)
    class Fixture:
        process=None
        url=station.url
        def measurement_runtime(self,end,scratch):return nullcontext(self)
        def verify_live(self):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
    # This peer has no driver. The pinned policy rejection is tested separately.
    stack.enter_context(patch('workbench.driver_runtime.require_owned_downstream'))
    stack.enter_context(patch('workbench.appium_build_reader.read',
                              side_effect=lambda *args:args[-1]()[0]))
    return Fixture()
