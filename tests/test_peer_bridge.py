"""Exercise the selected-scope path with local streams, no Android daemon."""
from contextlib import contextmanager, ExitStack
import hashlib
import json
import select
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
from unittest.mock import Mock, patch
from workbench.ui_http import DeadlineHTTP
from workbench.driver_errors import Halt

from local_station_fixture import Station, serve_fixture
from test_driver_candidate import ROOT, builder
from workbench.device_lease import DeviceLease
from workbench.guest_baseline import ServiceGeneration, _recv
from workbench.local_run_provider import prepare, serve_run
from workbench.run_helper_builds import _BUILDS, _SERVICE
from workbench.run_resource import _selected_scope
from workbench.peer_observation import _FOCUS, _SETTINGS, TARGET
from workbench.peer_bridge import _PAIR
from workbench.ui_elements import ELEMENT, FIELDS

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

    def launch_peer(self, endpoint, tid, key, end):
        assert (endpoint,tid,key)==(self.endpoint,7,self.key)
        self.events.append('launch')
        self.handle=object()
        return self.handle

    def confirm_peer_delete(self,handle,generation,sid,end):
        assert handle is self.handle and generation=='G' and sid=='uia2-7'
        self.events.append('receipt')
        if self.mode=='lost-confirm':raise TimeoutError()
        return False if self.mode=='refused-confirm' else True

    def observe_peer_exit(self,end):
        self.events.append('exit')
        return (self.handle if self.mode!='lost-exit' else object(),
                'G' if self.mode!='wrong-generation' else 'H',
                'uia2-7' if self.mode!='wrong-session' else 'uia2-8')

    def peer_instance(self, endpoint, tid, key, end):
        assert (endpoint,tid,key)==(self.endpoint,7,self.key)
        self.instance=object() if self.mode=='wrong-start' else getattr(self,'handle',object())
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
        self.pair_checks=[]
        self.busy_at=None
        self.requests=[]
        self.observed=[]
        self.moves=[]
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
    def measurement(self,held,end,*,cleanup=False):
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
                    if service==_PAIR.encode():
                        stage='terminal' if cleanup else 'baseline'
                        self.pair_checks.append(stage)
                        ok=stage!=self.busy_at
                        peer.sendall(b'OKAY'+(struct.pack('<BI',1,6)+b'match\n' if ok else b'')
                                     +struct.pack('<BIB',3,1,0 if ok else 54))
                        return
                    if service==_FOCUS.encode():
                        self.observed.append('focus')
                        ok=self.mode!='lost-focus' or self.observed.count('focus')<3
                        out=b'match\n' if ok else b''
                        peer.sendall(b'OKAY'+struct.pack('<BI',1,len(out))+out+struct.pack('<BIB',3,1,int(not ok)))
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
                    if self.observed:
                        from workbench.peer_bridge import _frame
                        if self.mode=='nav-partial-back' and self.moves==['tap'] and not cleanup:
                            prefix=peer.recv(4,socket.MSG_PEEK|socket.MSG_WAITALL)
                            if getattr(self,'partial_back',False):
                                assert prefix==b'POST' and _recv(peer,4,end)==prefix and peer.recv(1)==b''
                                self.observed.append('incomplete-back-frame')
                                return
                        request,_,body=_frame(peer,end)
                        if request==DELETE:
                            assert cleanup
                            assert body==b''
                            self.requests.append(DELETE)
                            value=None
                        elif request==b'POST /session/uia2-7/appium/settings HTTP/1.1':
                            assert json.loads(body)==_SETTINGS
                            self.observed.append('settings')
                            value=None
                        elif request in (b'POST /session/uia2-7/element/link/click HTTP/1.1',
                                         b'POST /session/uia2-7/element/replacement/click HTTP/1.1'):
                            assert not self.moves and json.loads(body)=={'element':request.split(b'/')[4].decode()}
                            self.moves.append('tap')
                            if self.mode in ('nav-lost','nav-no-tap-reply'):return
                            value=None
                        elif request==b'POST /session/uia2-7/back HTTP/1.1':
                            assert self.moves==['tap'] and json.loads(body)=={}
                            self.moves.append('back')
                            if self.mode=='nav-no-back-reply':return
                            value=None
                        else:
                            assert request==b'POST /session/uia2-7/elements HTTP/1.1'
                            assert json.loads(body)==dict(strategy='-android uiautomator',multiple=True,context='',
                                selector='new UiSelector().packageName("com.pengyou.cloneapp")')
                            self.observed.append('inventory')
                            if self.mode=='nav-missing-return' and self.moves==['tap','back']:
                                return
                            row={ELEMENT:'x',**{'attribute/'+field:'' for field in FIELDS}}
                            row.update({'attribute/package':'other' if self.mode=='foreign-row' else TARGET,
                                        'attribute/displayed':True,'attribute/content-desc':'home',
                                        'attribute/checkable':False})
                            value=[row]
                            if self.mode.startswith('nav-'):
                                if self.moves==['tap'] and self.mode!='nav-stayed':
                                    row['attribute/content-desc']='Catalog'
                                    if self.mode=='nav-drift' and self.observed.count('inventory')>3:
                                        row['attribute/content-desc']='Unexpected'
                                else:
                                    value.append({**row,ELEMENT:'link','attribute/content-desc':
                                                  'Help' if self.mode in ('nav-discover','nav-missing-return','nav-partial-back',
                                                      'nav-no-tap-reply','nav-no-back-reply') else 'Open',
                                                  'attribute/enabled':True,'attribute/clickable':True})
                                    if self.mode.startswith('nav-alias-'):
                                        value[-1].update({'attribute/content-desc':'Help',
                                            'attribute/text':None,'attribute/resource-id':TARGET+':id/detail'})
                                        if self.mode=='nav-alias-duplicate':
                                            value.append({**value[-1],ELEMENT:'second',
                                                          'attribute/resource-id':TARGET+':id/more'})
                                        if self.mode=='nav-alias-risk':
                                            value[-1]['attribute/resource-id']=TARGET+':id/delete'
                                        if self.mode=='nav-alias-drift' and self.observed.count('inventory')>1:
                                            value[-1]['attribute/resource-id']=TARGET+':id/changed'
                                    if self.mode.startswith('nav-toggle-'):
                                        value[-1]['attribute/content-desc']='Help'
                                        if self.mode=='nav-toggle-missing':value[-1].pop('attribute/checkable')
                                        elif self.mode=='nav-toggle-late':
                                            value[-1]['attribute/checkable']=self.observed.count('inventory')>=3
                                        else:value[-1]['attribute/checkable']=True
                                    if self.mode.startswith('nav-ref-'):
                                        value[-1]['attribute/content-desc']='Help'
                                        threshold={'nav-ref-select':2,'nav-ref-final':3}[self.mode]
                                        if self.observed.count('inventory')>=threshold:
                                            value[-1][ELEMENT]='replacement'
                        answer=json.dumps({'sessionId':'uia2-7','value':value},separators=(',',':')).encode()
                        length=len(answer)+int(self.mode=='short-row' and value is not None)
                        peer.sendall(f'HTTP/1.1 200 OK\r\nContent-Length: {length}\r\n\r\n'.encode()+answer)
                        return
                    expected=wire(first,body)
                    assert _recv(peer,len(expected),end)==expected
                    self.requests.append(first)
                    value=dict(json.loads(BODY),sessionId='uia2-7') if first==POST else None
                    reply=json.dumps(dict(sessionId='uia2-7',value=value)).encode()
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
    def test_pair_filter_is_fixed_and_reduces_locally(self):
        # No Android tools, PATH lookup or inherited shell initialization.
        script = _PAIR.removeprefix('shell,v2,raw:')
        stubs = """
am() { [ "$*" = get-current-user ] || exit 8; echo "$USER_ID"; }
pm() {
    [ "$*" = 'list instrumentation io.appium.uiautomator2.server' ] || exit 8
    echo "instrumentation:io.appium.uiautomator2.server.test/$RUNNER (target=io.appium.uiautomator2.server)"
    return "$PM"
}
pidof() {
    case "$1" in
        io.appium.uiautomator2.server) code=$SERVER ;;
        io.appium.uiautomator2.server.test) code=$TEST ;;
        *) exit 8 ;;
    esac
    [ -z "$PID_OUTPUT" ] || echo "$PID_OUTPUT"
    return "$code"
}
"""
        base = dict(USER_ID='0', RUNNER='androidx.test.runner.AndroidJUnitRunner',
                    PM='0', SERVER='1', TEST='1', PATH='')
        for change, result in [({},0),({'USER_ID':'1'},51),({'PM':'1'},52),
                               ({'RUNNER':'different'},53),({'SERVER':'0'},54),
                               ({'TEST':'0'},54),({'TEST':'127'},54),({'PID_OUTPUT':'42'},54)]:
            with self.subTest(change=change):
                proc=subprocess.run(['/bin/sh'],input=stubs+script,env=base|change,
                                    capture_output=True,text=True,timeout=2)
                self.assertEqual((proc.returncode,proc.stdout,proc.stderr),
                                 (result,'match\n' if not result else '',''))

    def test_child_requires_both_station_hooks(self):
        for missing in ('launch_peer','observe_peer_exit','confirm_peer_delete'):
            station=Ticket('healthy')
            setattr(station,missing,None)
            with self.scope(Endpoint('healthy'),station) as (terminal,end):
                with self.assertRaisesRegex(ValueError,'driver_peer_unverified'):
                    with terminal.bridge.child_pipes():self.fail('child handoff')
                self.assertEqual(terminal.bridge.phase,'unused')
                self.assertNotIn('launch',station.events)

    def test_child_delete_receipt_precedes_exit_only_for_complete_inner_success(self):
        from workbench.peer_bridge import _CREATE, _frame
        for mode in ('healthy','accepted','short','lost-confirm','refused-confirm','lost-exit'):
            endpoint,station=Endpoint('healthy'),Ticket(mode)
            with self.subTest(mode=mode),self.scope(endpoint,station) as (terminal,end),ExitStack() as stack:
                b=terminal.bridge
                pipes=stack.enter_context(b.child_pipes())
                outer,client=socket.socketpair()
                stack.enter_context(outer)
                stack.enter_context(client)
                def launch():
                    pipes[-1].sendall(b'["launch","'+_CREATE.encode()+b'"]\n')
                    if _recv(pipes[-1],16,end)==b'["launch",true]\n':
                        pipes[0].sendall(wire(POST,BODY))
                child=threading.Thread(target=launch)
                child.start()
                b.exchange(end,outer=outer)
                child.join(2)
                self.assertFalse(child.is_alive())
                self.assertIn(b'uia2-7',_frame(pipes[0],end)[2])
                terminal.started(station,'/session/fixture',station.creation,end)
                endpoint.mode=mode
                pipes[1].sendall(wire(DELETE,b''))
                confirmed=mode in ('healthy','lost-exit')
                if confirmed:
                    def exited():
                        if _frame(pipes[1],end)[2]==b'{"value":null}':
                            pipes[-1].sendall(b'["exit","uia2-7"]\n')
                    child=threading.Thread(target=exited)
                    child.start()
                if mode=='healthy':
                    b.exchange(end,outer=outer)
                    self.assertEqual(b.lifecycle,'exited')
                else:
                    with self.assertRaises((ValueError,TimeoutError)):b.exchange(end,outer=outer)
                    self.assertEqual(b.phase,'uncertain')
                if confirmed:
                    child.join(2)
                    self.assertFalse(child.is_alive())
                    self.assertLess(station.events.index('receipt'),station.events.index('exit'))
                else:
                    self.assertFalse(select.select([pipes[1]],[],[],0)[0])
                with self.assertRaises(ValueError):b.exchange(end,outer=outer)
                self.assertEqual(endpoint.requests,[POST,DELETE])
                self.assertEqual(station.events.count('receipt'),int(mode not in ('accepted','short')))
                self.assertEqual(station.events.count('exit'),int(confirmed))

    def test_child_control_checks_digest_and_current_instance(self):
        from workbench.peer_bridge import _CREATE
        for mode in ('healthy','bad-body','wrong-start','premature-wire'):
            station=Ticket(mode)
            with self.scope(Endpoint('healthy'),station) as (terminal,end),ExitStack() as stack:
                bridge=terminal.bridge
                pipes=stack.enter_context(bridge.child_pipes())
                outer,client=socket.socketpair()
                stack.enter_context(outer)
                stack.enter_context(client)
                if mode=='premature-wire':pipes[0].sendall(b'POST')
                digest='0'*64 if mode=='bad-body' else _CREATE
                pipes[-1].sendall(json.dumps(['launch',digest],separators=(',',':')).encode()+b'\n')
                if mode=='healthy':
                    bridge._lifecycle(end,outer,exiting=False)
                    self.assertEqual(pipes[-1].recv(64),b'["launch",true]\n')
                    self.assertEqual(bridge.lifecycle,'running')
                else:
                    with self.assertRaises(ValueError):bridge._lifecycle(end,outer,exiting=False)
                    self.assertFalse(select.select([pipes[-1]],[],[],0)[0])
                self.assertEqual(station.events.count('launch'),int(mode in ('healthy','wrong-start')))
                self.assertEqual(bridge.attempted,[])

    @contextmanager
    def scope(self, endpoint, station, signed=None):
        profile=dict(serial='synthetic',package='com.pengyou.cloneapp',authorization_ref=station.grant)
        if signed is None:
            with patch('workbench.local_run_provider._installed_station',return_value=station):
                plan=prepare(profile)
        else:
            plan=prepare(signed)
        end=time.monotonic()+10
        with tempfile.TemporaryDirectory() as d,DeviceLease('synthetic',d) as lease,ExitStack() as stack:
            if signed is not None:
                plan.station.host.account.return_value=Path(d)
            client=stack.enter_context(serve_run(plan,lease,end))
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

    def pump(self, mode, root=None):
        endpoint,station=Endpoint('healthy'),Ticket('healthy')
        with self.scope(endpoint,station) as (terminal,end),ExitStack() as stack:
            errors=[]
            if mode!='unarmed':
                pipes=stack.enter_context(terminal.bridge.pipes())
                reads=stack.enter_context(terminal.bridge.observation_pipe())
                reads.settimeout(3)
                if mode!='missing-dispatch':
                    dispatch=stack.enter_context(terminal.bridge.dispatch_pipes())
                    for pipe in dispatch:pipe.settimeout(3)
                for pipe in pipes:pipe.settimeout(3)
            if root:
                fds=tuple(s.fileno() for s in pipes)
                child=subprocess.Popen(['node','tests/owned_wire_case.mjs',str(root),'core-pump',*map(str,fds)],
                    cwd=ROOT,pass_fds=fds,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
                def reap():
                    if child.poll() is None:child.kill()
                    child.communicate()
                stack.callback(reap)
                for pipe in pipes:pipe.close()
            def nested(method):
                if mode=='early-'+method:return
                try:
                    deleting=method=='DELETE'
                    grant=json.loads(dispatch[int(deleting)].recv(1024))
                    self.assertEqual(grant[:3],[method,'/session/fixture' if deleting else '/session',
                                                 station.deletion if deleting else station.creation])
                    if root:
                        child.stdin.write(method.encode()+b'\n')
                        child.stdin.flush()
                        self.assertEqual(child.stdout.readline(),b'deleted\n' if deleting else b'opened\n')
                    else:
                        pipe=pipes[int(deleting)]
                        pipe.sendall(wire(DELETE,b'') if deleting else wire(POST,BODY))
                        reply=b'{"value":null}' if deleting else b'{"value":{"sessionId":"uia2-7"}}'
                        from workbench.peer_bridge import _frame
                        self.assertEqual(_frame(pipe,end)[2],reply)
                except BaseException as exc:errors.append(exc)
            def focus(req):
                nonce=req.headers['x-workbench-observe']
                reads.sendall(json.dumps([nonce,'/session/fixture','focus',req.client_address[1],
                    req.server.server_port],separators=(',',':')).encode()+b'\n')
                self.assertEqual(json.loads(reads.recv(1024)),[nonce,TARGET])
            runtime=serve_fixture(station,stack,nested,focus)
            http=DeadlineHTTP(runtime.url,Mock(),5,8)
            stack.callback(http.close)
            http.resource_guard=terminal.check
            http.peer_bridge=terminal.bridge
            host,port=endpoint.address
            caps={'appium:remoteAdbHost':host,'appium:adbPort':port}
            def create():
                return http.request('POST','/session',{'capabilities':{'alwaysMatch':caps}})
            if mode in ('early-POST','unarmed','missing-dispatch'):
                with self.assertRaises(Halt):create()
                self.assertEqual(endpoint.requests,[])
                self.assertIsNone(http.creation_nonce)
                self.assertTrue(http.quarantined)
                self.assertEqual(http.may_have_sent,mode=='early-POST')
                return
            self.assertEqual(create()['value']['sessionId'],'fixture')
            session='/session/fixture'
            terminal.started(runtime,session,http.creation_nonce,end)
            http.request('GET',session+'/appium/device/current_package')
            self.assertEqual(endpoint.requests,[POST])
            def close():
                return http.request('DELETE',session,cleanup=True,category='cleanup')
            if mode=='early-DELETE':
                with self.assertRaises(Halt):close()
                self.assertTrue(http.quarantined)
                self.assertIsNone(http.cleanup_exchange)
                self.assertEqual(endpoint.requests,[POST])
                return
            self.assertEqual(close(),{'value':None})
            self.assertFalse(errors)
            self.assertEqual(endpoint.requests,[POST,DELETE])
            self.assertEqual(terminal(runtime,session,http.cleanup_exchange,end)['generation'],'G')
            if root:self.assertEqual(child.wait(timeout=3),0)

    def test_outer_wait_pumps_only_matching_inner_exchange(self):
        for mode in ('healthy','early-POST','early-DELETE','unarmed','missing-dispatch'):
            with self.subTest(mode=mode):self.pump(mode)

    def appium(self, root, mode):
        with ExitStack() as outer:
            self._appium(root,mode,outer)

    def sandboxed(self,runtime,dest,mode,outer):
        from types import SimpleNamespace
        from workbench.owned_appium_child import launched
        from workbench.ui_profile import policy_capabilities
        from workbench.ui_android import AndroidExplorerTransport
        from workbench.ui_observation import ScopedObserver
        reader=SimpleNamespace(runtime=runtime,node=Path(shutil.which('node')).resolve(),
                               candidate=Path(os.environ['WB_HOST_DRIVER_CANDIDATE']).resolve(),
                               reader_core=dest)
        endpoint,station=Endpoint('nav-return'),Ticket(mode)
        caps=policy_capabilities('synthetic',TARGET,'.Home',8201)
        device,signed,host=self.navigation_fixture(outer,station,'nav-return')
        with self.scope(endpoint,station,signed) as (terminal,end):
            with launched(reader,terminal.bridge,caps,end) as (child,url):
                http=DeadlineHTTP(url,Mock(),7,40)
                try:
                    http.resource_guard=terminal.check
                    http.peer_bridge=terminal.bridge
                    if mode=='wrong-start':
                        with self.assertRaises(Halt):
                            http.request('POST','/session',dict(capabilities=dict(alwaysMatch=caps,firstMatch=[{}])))
                        self.assertTrue(http.quarantined)
                        self.assertEqual(endpoint.requests,[])
                        self.assertEqual(terminal.bridge.lifecycle,'launch_pending')
                        return
                    response=http.request('POST','/session',dict(capabilities=dict(alwaysMatch=caps,firstMatch=[{}])))
                    session='/session/'+response['value']['sessionId']
                    # Synthetic observer only; never a production authorization.
                    station.url,station.observed_session,station.creation=url,session,http.creation_nonce
                    terminal.started(station,session,http.creation_nonce,end)
                    self.assertEqual(host.activated,['run'])
                    device.session=session
                    device.observer=ScopedObserver(http,session.split('/')[-1],TARGET,
                        navigation=[tuple(v) for v in device.profile['navigation']],anchors=[('content-desc','home')])
                    device.adapter=AndroidExplorerTransport(http,device.observer,http.journal)
                    device.tap({'desc':'Open'})
                    self.assertEqual(device.observer.nodes[0][1]['content-desc'],'Catalog')
                    device.rule_back()
                    self.assertEqual(device.observer.nodes[0][1]['content-desc'],'home')
                    self.assertEqual(endpoint.moves,['tap','back'])
                    if mode=='wrong-session':
                        with self.assertRaises(Halt):
                            http.request('DELETE',session,cleanup=True,category='cleanup')
                        self.assertTrue(http.quarantined)
                        self.assertEqual(endpoint.requests,[POST,DELETE])
                        self.assertEqual(terminal.bridge.lifecycle,'exit_pending')
                        self.assertNotIn('terminal',station.events)
                        return
                    self.assertEqual(http.request('DELETE',session,cleanup=True,category='cleanup'),{'value':None})
                    station.deletion=http.cleanup_exchange[1]
                    self.assertEqual(terminal(station,session,http.cleanup_exchange,end)['generation'],'G')
                    self.assertEqual(endpoint.requests,[POST,DELETE])
                finally:
                    http.close()
            self.assertEqual(child.returncode,0)

    def navigation_fixture(self,outer,station,mode):
        from test_station_deployment import enroll
        from test_driver_entry import EntryTests
        from workbench.driver_entry import ScopedLegacyDevice
        fixture=EntryTests()
        fixture.setUp()
        outer.callback(fixture.doCleanups)
        fixture.task['package']=TARGET
        fixture.profile.update(package=TARGET,serial='synthetic',activity='.Home',system_port=8201)
        fixture.write()
        device=ScopedLegacyDevice(TARGET,fixture.p,fixture.t,fixture.root/'trace')
        signed=dict(device.profile,_invocation={'command':'run'})
        if mode=='nav-other':signed['navigation']=[['content-desc','Different']]
        return device,signed,enroll(outer,fixture.root,station)

    def _appium(self,root,mode,outer):
        from workbench.ui_profile import policy_capabilities
        endpoint,station=Endpoint(mode),Ticket('healthy')
        caps=policy_capabilities('synthetic','com.pengyou.cloneapp','.Home',8201)
        signed=None
        if mode.startswith('nav-'):
            device,signed,host=self.navigation_fixture(outer,station,mode)
        station.mode=mode
        with self.scope(endpoint,station,signed) as (terminal,end),terminal.bridge.child_pipes() as pipes,ExitStack() as stack:
            fds=tuple(s.fileno() for s in pipes)
            child=subprocess.Popen([shutil.which('node'),'tests/owned_appium_case.mjs',str(root),*map(str,fds)],
                cwd=ROOT,pass_fds=fds,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                bufsize=0,env={'WB_HOST_DRIVER_RUNTIME':os.environ['WB_HOST_DRIVER_RUNTIME']})
            def reap():
                if child.poll() is None:child.kill()
                child.communicate()
            stack.callback(reap)
            for s in pipes:s.close()
            def read():
                self.assertTrue(select.select([child.stdout],[],[],3)[0])
                line=child.stdout.readline()
                self.assertTrue(line,'Appium child exited')
                return json.loads(line)
            child.stdin.write(json.dumps(dict(caps=caps,mode=mode)).encode()+b'\n')
            port=read()
            self.assertIs(type(port),int)
            station.url=f'http://127.0.0.1:{port}'
            http=DeadlineHTTP(station.url,Mock(),7,40)
            stack.callback(http.close)
            http.resource_guard=terminal.check
            http.peer_bridge=terminal.bridge
            deliver=terminal.bridge.dispatched
            def dispatch(conn,method,path,nonce,limit):
                if mode=='unbound-'+method:
                    other=Mock(wraps=conn)
                    other.getsockname.return_value=('127.0.0.1',conn.getsockname()[1]^1)
                    conn=other
                if mode=='nonce-'+method:
                    nonce=('1' if nonce[0]=='0' else '0')+nonce[1:]
                deliver(conn,method,path,nonce,limit)
            terminal.bridge.dispatched=dispatch
            if mode=='wrong-target':caps['appium:appPackage']='other.fixture'
            def create():
                return http.request('POST','/session',dict(capabilities=dict(alwaysMatch=caps,firstMatch=[{}])))
            if mode in ('wrong-target','unbound-POST','nonce-POST','wrong-start'):
                with self.assertRaises(Halt):create()
                self.assertTrue(http.quarantined)
                self.assertEqual(endpoint.requests,[])
                self.assertIsNone(http.creation_nonce)
                self.assertRegex(read(),r'^[a-f0-9]{32}$')
                self.assertEqual(terminal.bridge.attempted,[])
                self.assertEqual(station.events.count('launch'),int(mode=='wrong-start'))
                return
            session='/session/'+create()['value']['sessionId']
            station.creation=read()
            self.assertEqual(station.events.count('launch'),1)
            self.assertEqual(terminal.bridge.lifecycle,'running')
            station.observed_session='/session/'+read()['id']
            self.assertNotEqual(session,'/session/uia2-7')
            terminal.started(station,session,http.creation_nonce,end)
            if mode.startswith('nav-'):
                from workbench.ui_android import AndroidExplorerTransport
                from workbench.ui_observation import ScopedObserver
                self.assertEqual(host.activated,['run'])
                device.session=session
                device.observer=ScopedObserver(http,session.split('/')[-1],TARGET,
                    navigation=[tuple(v) for v in device.profile['navigation']],anchors=[('content-desc','home')])
                device.adapter=AndroidExplorerTransport(http,device.observer,http.journal)
                if mode in ('nav-other','nav-lost'):
                    with self.assertRaises(Halt):device.tap({'desc':'Open'})
                    self.assertEqual(endpoint.moves,[] if mode=='nav-other' else ['tap'])
                    self.assertIsNone(device.adapter.last_completed_command)
                else:
                    first=device.tap({'desc':'Open'})
                    self.assertEqual(endpoint.moves,['tap'])
                    if mode in ('nav-stayed','nav-drift'):
                        with self.assertRaises(Halt):device.rule_back()
                        self.assertEqual(endpoint.moves,['tap'])
                    else:
                        self.assertEqual(device.observer.nodes[0][1]['content-desc'],'Catalog')
                        second=device.rule_back()
                        self.assertEqual(device.observer.nodes[0][1]['content-desc'],'home')
                        self.assertEqual(endpoint.moves,['tap','back'])
                        self.assertEqual(first['session'],second['session'])
                        self.assertNotEqual(first['dispatch_id'],second['dispatch_id'])
                        self.assertLessEqual(len(endpoint.services)-len(endpoint.pair_checks)+5,32)
            if mode in ('healthy','foreign-row','lost-focus','short-row'):
                from workbench.driver_entry import ScopedLegacyDevice
                from workbench.ui_observation import ScopedObserver
                from xml.etree import ElementTree
                from test_driver_entry import EntryTests
                fixture=EntryTests()
                fixture.setUp()
                stack.callback(fixture.doCleanups)
                fixture.task['package']=TARGET
                fixture.profile.update(package=TARGET,serial='synthetic',activity='.Home',system_port=8201)
                fixture.write()
                device=ScopedLegacyDevice(TARGET,fixture.p,fixture.t,fixture.root/'trace')
                device.session=session
                device.observer=ScopedObserver(http,session.split('/')[-1],TARGET,anchors=[('content-desc','home')])
                if mode=='healthy':
                    xml=ElementTree.fromstring(device.source())
                    self.assertEqual(xml[0].attrib['content-desc'],'home')
                    self.assertEqual(xml[0].attrib['package'],TARGET)
                    receipt=device.assertion_receipt('expect',{'desc':'home'})
                    self.assertEqual(receipt['links'],dict(before='http-4',inventory='http-5',after='http-6'))
                    self.assertEqual(endpoint.observed,['focus','settings','focus','inventory','focus'])
                else:
                    with self.assertRaises(Halt):device.source()
                    self.assertIsNone(device._assertion_snapshot)
                    self.assertTrue(http.quarantined)
                    self.assertEqual(endpoint.observed,['focus','settings','focus','inventory']+
                                     (['focus'] if mode=='lost-focus' else []))
            def close():
                return http.request('DELETE',session,cleanup=True,category='cleanup')
            if mode in ('unbound-DELETE','nonce-DELETE','lost-exit','wrong-generation','wrong-session'):
                with self.assertRaises(Halt):close()
                self.assertTrue(http.quarantined)
                self.assertIsNone(http.cleanup_exchange)
                self.assertRegex(read(),r'^[a-f0-9]{32}$')
                observed=mode not in ('unbound-DELETE','nonce-DELETE')
                self.assertEqual(station.events.count('exit'),int(observed))
                self.assertNotEqual(terminal.bridge.phase,'deleted')
                self.assertEqual(endpoint.requests,[POST,DELETE] if observed else [POST])
                self.assertNotIn('terminal',station.events)
                return
            self.assertEqual(close(),{'value':None})
            station.deletion=read()
            self.assertEqual(http.quarantined,mode in ('foreign-row','lost-focus','short-row',
                                                       'nav-other','nav-lost','nav-stayed','nav-drift'))
            self.assertEqual(station.events.count('exit'),1)
            self.assertEqual(terminal.bridge.lifecycle,'exited')
            self.assertEqual(endpoint.requests,[POST,DELETE])
            self.assertEqual(terminal(station,session,http.cleanup_exchange,end)['generation'],'G')
            child.stdin.write(b'finish\n')
            self.assertEqual(child.wait(timeout=3),0)

    @unittest.skipUnless(os.getenv('WB_HOST_DRIVER_RUNTIME') and os.getenv('WB_HOST_DRIVER_CANDIDATE')
                         and shutil.which('node'),'pinned host only')
    def test_pinned_appium_lifecycle_router(self):
        from workbench.driver_runtime import verify_code, _verify_reader_core
        runtime=Path(os.environ['WB_HOST_DRIVER_RUNTIME']).resolve()
        verify_code(runtime,os.environ['WB_HOST_DRIVER_CANDIDATE'],shutil.which('node'))
        with tempfile.TemporaryDirectory() as d:
            dest=Path(d)/'driver'
            builder.build(runtime/'node_modules/appium-uiautomator2-driver',dest,route_a=True)
            _verify_reader_core(runtime,dest)
            if os.uname().sysname=='Darwin':
                for mode in ('healthy','wrong-start','wrong-session'):
                    with self.subTest(sandboxed=mode),ExitStack() as outer:
                        self.sandboxed(runtime,dest,mode,outer)
            for mode in ('healthy','wrong-target','wrong-start','wrong-generation','wrong-session',
                         'unbound-POST','unbound-DELETE',
                         'nonce-POST','nonce-DELETE','lost-exit','foreign-row','lost-focus','short-row',
                         'nav-return','nav-other','nav-stayed','nav-lost','nav-drift'):
                with self.subTest(mode=mode):
                    self.appium(dest/'build/lib/uiautomator2-server',mode)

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
            self.pump('healthy',dest/'build/lib/uiautomator2-server')
