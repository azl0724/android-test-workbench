"""Exercise the selected-scope path with local streams, no Android daemon."""
from contextlib import contextmanager, ExitStack
import hashlib
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from local_station_fixture import Station
from test_driver_candidate import ROOT, builder
from workbench.device_lease import DeviceLease
from workbench.guest_baseline import ServiceGeneration, _recv
from workbench.local_run_provider import prepare, serve_run
from workbench.run_helper_builds import _BUILDS, _SERVICE
from workbench.run_resource import _selected_scope

BODY=b'{"capabilities":{"firstMatch":[{"platformName":"Android"}],"alwaysMatch":{}}}'
POST=b'POST /session HTTP/1.1'
DELETE=b'DELETE /session/uia2-7 HTTP/1.1'


def wire(first, body):
    return (first+b'\r\nHost: 127.0.0.1\r\nConnection: close\r\nContent-Type: application/json\r\n'
            +b'Content-Length: '+str(len(body)).encode()+b'\r\n\r\n'+body)


class Ticket(Station):
    url='fixture'
    creation='b'*32
    deletion='a'*32

    def peer_instance(self, endpoint, tid, key, end):
        assert (endpoint,tid,key)==(self.endpoint,7,self.key)
        self.instance=object()
        return self.instance, 'other' if self.mode=='mixed' else 'G', hashlib.sha256(BODY).hexdigest()

    def owns_peer(self, instance, generation, endpoint, tid, stream, end):
        assert instance is self.instance and endpoint is self.endpoint and tid==7
        if stream is not None and self.mode=='foreign':return False
        if stream is not None and self.mode=='expired':
            time.sleep(max(0,end-time.monotonic())+.005)
        return True


class Endpoint:
    def __init__(self,mode):
        self.mode=mode
        self.generation=ServiceGeneration()
        self.services=[]
        self.requests=[]
        self.errors=[]

    @contextmanager
    def selection(self,serial,live,end):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0))
            listener.listen()
            self.address=listener.getsockname()
            with socket.create_connection(self.address) as held,listener.accept()[0] as self.remote:
                yield held,dict(reply='OKAY',transport_id=7),lambda limit=None:None,os.getpid()

    @contextmanager
    def measurement(self,held,end):
        client,peer=socket.socketpair()
        def frame():
            return _recv(peer,int(_recv(peer,4,end),16),end)
        def serve():
            with peer:
                try:
                    assert frame()==b'host:tport:serial:synthetic'
                    tid=8 if self.services and self.mode=='changed' else 7
                    peer.sendall(b'OKAY'+struct.pack('=Q',tid))
                    if tid==8:
                        peer.settimeout(2)
                        assert peer.recv(1)==b''
                        return
                    service=frame()
                    self.services.append(service)
                    if service==_SERVICE.encode():
                        raw=''.join(f'{b.package} {b.version} {b.sha256}\n' for b in _BUILDS).encode()
                        peer.sendall(b'OKAY'+struct.pack('<BI',1,len(raw))+raw+struct.pack('<BIB',3,1,0))
                        return
                    assert service==b'tcp:6790'
                    if self.mode=='disconnect':
                        self.remote.shutdown(socket.SHUT_WR)
                        assert held.recv(1,socket.MSG_PEEK)==b''
                    if self.mode=='revoked':self.generation.revoke()
                    peer.sendall(b'OKAY')
                    peer.settimeout(2)
                    if self.mode in ('foreign','disconnect','revoked','expired'):
                        assert peer.recv(1)==b''
                        return
                    first,body=(DELETE,b'') if self.requests else (POST,BODY)
                    expected=wire(first,body)
                    assert _recv(peer,len(expected),end)==expected
                    self.requests.append(first)
                    reply=b'{"value":{"sessionId":"uia2-7"}}' if first==POST else b'{"value":null}'
                    status=202 if self.mode=='accepted' and first==DELETE else 200
                    length=len(reply)+int(self.mode=='short')
                    peer.sendall(f'HTTP/1.1 {status} OK\r\nContent-Length: {length}\r\n\r\n'.encode()+reply)
                except BaseException as exc:
                    self.errors.append(exc)
        worker=threading.Thread(target=serve,daemon=True)
        worker.start()
        try:
            with client:yield client,lambda:None
        finally:
            worker.join(3)
            assert not worker.is_alive()
            if self.errors:raise AssertionError(self.errors)


class BridgeTests(unittest.TestCase):
    @contextmanager
    def scope(self, endpoint, station):
        profile=dict(serial='synthetic',package='com.pengyou.cloneapp',authorization_ref=station.grant)
        with patch('workbench.local_run_provider._installed_station',return_value=station):
            plan=prepare(profile)
        end=time.monotonic()+10
        with tempfile.TemporaryDirectory() as d,DeviceLease('synthetic',d) as lease,serve_run(plan,lease,end) as client:
            with client.phase('reserve',dict(resource=lease.key,lease=lease.verification_key),'release',end):
                client.exchange('ready',{},end)
                with _selected_scope('synthetic',lease,client,lambda:None,end,endpoint=endpoint,
                                     authorization=station.grant) as (_,terminal):
                    yield terminal,end

    def lifecycle(self,mode,root=None):
        endpoint,station=Endpoint(mode),Ticket(mode)
        with self.scope(endpoint,station) as (terminal,end),terminal.bridge.pipes() as pipes,ExitStack() as stack:
            b=terminal.bridge
            if root is not None:
                fds=tuple(s.fileno() for s in pipes)
                child=subprocess.Popen(['node','tests/owned_wire_case.mjs',str(root),'core-healthy',*map(str,fds)],
                    cwd=ROOT,pass_fds=fds,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
                def reap():
                    if child.poll() is None:child.kill()
                    child.communicate()
                stack.callback(reap)
                for s in pipes:s.close()
            else:
                for s in pipes:s.settimeout(2)
                pipes[0].sendall(wire(POST,b'wrong' if mode=='changed-body' else BODY))
            if mode in ('changed','changed-body','foreign','short','disconnect','revoked','expired'):
                with self.assertRaises(ValueError):
                    b.exchange(time.monotonic()+.25 if mode=='expired' else end)
                with self.assertRaises(ValueError):b.exchange(end)
                self.assertEqual(b.phase,'uncertain')
                self.assertEqual(b.attempted,['POST'] if mode=='short' else [])
                self.assertEqual(endpoint.requests,[POST] if mode=='short' else [])
                if mode in ('changed','changed-body'):self.assertEqual(endpoint.services,[_SERVICE.encode()])
                self.assertFalse(endpoint.errors)
                return
            b.exchange(end)
            if mode=='mixed':
                with self.assertRaisesRegex(ValueError,'start_unverified'):
                    terminal.started(station,'/session/fixture',station.creation,end)
                self.assertEqual(endpoint.requests,[POST])
                return
            terminal.started(station,'/session/fixture',station.creation,end)
            if root is None:
                self.assertIn(b'uia2-7',pipes[0].recv(1024))
                pipes[1].sendall(wire(DELETE.replace(b'uia2-7',b'foreign') if mode=='wrong-id' else DELETE,b''))
            exchange=('/session/fixture',station.deletion,'http-1',200)
            if mode in ('accepted','wrong-id'):
                with self.assertRaises(ValueError):b.exchange(end)
                with self.assertRaises(ValueError):terminal(station,'/session/fixture',exchange,end)
                self.assertEqual(endpoint.requests,[POST] if mode=='wrong-id' else [POST,DELETE])
                self.assertNotIn('terminal',station.events)
                return
            b.exchange(end)
            if root is None:self.assertIn(b'null',pipes[1].recv(1024))
            else:
                _,stderr=child.communicate(timeout=4)
                self.assertEqual(child.returncode,0,stderr[:300])
            self.assertEqual(b.phase,'deleted')
            self.assertEqual(endpoint.requests,[POST,DELETE])
            self.assertNotIn('terminal',station.events)
            if mode=='lost_exit':
                with self.assertRaises(ValueError):terminal(station,'/session/fixture',exchange,end)
            else:self.assertEqual(terminal(station,'/session/fixture',exchange,end)['generation'],'G')
            with self.assertRaises(ValueError):b.exchange(end)

    def test_transport_and_instance(self):
        for mode in ('healthy','changed','changed-body','foreign','short','disconnect','revoked','expired',
                     'wrong-id','accepted','mixed','lost_exit'):
            with self.subTest(mode=mode):
                if mode in ('disconnect','revoked'):
                    with self.assertRaisesRegex(ValueError,'driver_run_provider_closed'):
                        self.lifecycle(mode)
                else:
                    self.lifecycle(mode)

    @unittest.skipUnless(os.getenv('WB_HOST_DRIVER_RUNTIME') and shutil.which('node'),'pinned host only')
    def test_detached_core_to_selected_transport(self):
        runtime=Path(os.environ['WB_HOST_DRIVER_RUNTIME']).resolve()
        with tempfile.TemporaryDirectory() as d:
            dest=Path(d)/'driver'
            builder.build(runtime/'node_modules/appium-uiautomator2-driver',dest,route_a=True)
            from workbench.driver_runtime import _verify_reader_core
            _verify_reader_core(runtime,dest)
            self.lifecycle('healthy',dest/'build/lib/uiautomator2-server')
