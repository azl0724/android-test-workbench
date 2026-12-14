"""Real HTTP over private socketpairs. No listeners, ADB or device authority."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import unittest

from test_driver_candidate import ROOT, builder


@unittest.skipUnless(os.name=='posix' and shutil.which('node'),'Node and descriptor passing')
class OwnedWireTests(unittest.TestCase):
    def exercise(self,root,mode,core=False):
        with ExitStack() as stack:
            pairs=[socket.socketpair() for _ in range(2)]
            for pair in pairs:
                for sock in pair:
                    stack.enter_context(sock)
            fds=[child.fileno() for _,child in pairs]
            proc=subprocess.Popen(['node','tests/owned_wire_case.mjs',str(root),
                ('core-' if core else '')+mode,*map(str,fds)],cwd=ROOT,pass_fds=fds,
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
            for _,child in pairs:child.close()
            commands=[]
            try:
                for index,(sock,_) in enumerate(pairs):
                    sock.settimeout(8)
                    with sock.makefile('rb') as stream:
                        first=stream.readline()
                        if not first:break
                        commands.append(first)
                        headers={}
                        while True:
                            line=stream.readline()
                            if line==b'\r\n':break
                            k,v=line.split(b':',1)
                            headers[k.lower()]=v.strip()
                        body=stream.read(int(headers[b'content-length']))
                        if not index:
                            self.assertEqual(json.loads(body),dict(capabilities=dict(
                                firstMatch=[{'platformName':'Android'}],alwaysMatch={})))
                        else:self.assertEqual(body,b'')
                        if mode=='stall':
                            self.assertEqual(stream.read(1),b'')
                            break
                        sid='../foreign' if mode=='wrong-id' else 'uia2-7'
                        reply=json.dumps(dict(value=None if index else dict(sessionId=sid))).encode()
                        if mode=='duplicate':
                            reply=br'{"value":{"sessionId":"other","session\u0049d":"uia2-7"}}'
                        status=202 if index and mode=='accepted' else 200
                        extra=int(mode==('short-delete' if index else 'short-post'))
                        wire=f'HTTP/1.1 {status} OK\r\nConnection: close\r\nContent-Length: {len(reply)+extra}\r\n\r\n'
                        sock.sendall(wire.encode()+reply)
                        sock.shutdown(socket.SHUT_WR)
                _,stderr=proc.communicate(timeout=8)
                self.assertEqual(proc.returncode,0,stderr.decode()[:500])
            finally:
                if proc.poll() is None:proc.kill()
                proc.communicate()
            expected=[b'POST /session HTTP/1.1\r\n',b'DELETE /session/uia2-7 HTTP/1.1\r\n']
            count=0 if mode in ('cancel','changed') else 1 if mode in ('short-post','wrong-id','stall','duplicate') else 2
            self.assertEqual(commands,expected[:count])

    def test_wire_without_sdk(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'package.json').write_text('{"type":"module"}')
            for src,dest in [('owned_peer_session.mjs','owned-peer.js'),('owned_peer_wire.mjs','owned-wire.js')]:
                shutil.copyfile(ROOT/'scripts'/src,root/dest)
            for mode in ('healthy','cancel','changed','duplicate','short-post','wrong-id','stall','accepted','short-delete','no-exit'):
                with self.subTest(mode=mode):self.exercise(root,mode)

    @unittest.skipUnless(os.getenv('WB_HOST_DRIVER_RUNTIME'),'pinned host only')
    def test_wire_with_real_detached_core(self):
        runtime=Path(os.environ['WB_HOST_DRIVER_RUNTIME']).resolve()
        with tempfile.TemporaryDirectory() as d:
            dest=Path(d)/'driver'
            builder.build(runtime/'node_modules/appium-uiautomator2-driver',dest,route_a=True)
            for mode in ('healthy','short-post','accepted','no-exit'):
                with self.subTest(mode=mode):
                    self.exercise(dest/'build/lib/uiautomator2-server',mode,True)
