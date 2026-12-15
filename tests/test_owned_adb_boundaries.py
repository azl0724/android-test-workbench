"""Exercise a real inherited listener and delayed exit without any Android tools."""
from contextlib import ExitStack, contextmanager
from pathlib import Path
import hashlib
import errno
import fcntl
import json
import os
import signal
import shutil
from types import SimpleNamespace
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from workbench.device_lease import DeviceLease
from workbench import owned_adb as owner
from workbench import run_resource
from workbench.run_helper_builds import _BUILDS, _SERVICE

PEER = """
import signal, socket, sys, struct
if sys.argv[2]=='wait':signal.signal(signal.SIGTERM, signal.SIG_IGN)
def frame(conn):
    head=conn.recv(4,socket.MSG_WAITALL)
    return conn.recv(int(head,16),socket.MSG_WAITALL) if head else None
held=None
with socket.socket(fileno=int(sys.argv[1])) as listener:
    while True:
        conn,_=listener.accept()
        command=frame(conn)
        if command==b'host:tport:serial:synthetic':
            print('selected',flush=True)
            tid=8 if held and sys.argv[2]=='changed' else 7
            conn.sendall(b'OKAY'+struct.pack('=Q',tid))
            if held is None:
                held=conn
                continue
            with conn:
                query=frame(conn)
                if query is None: continue
                assert tid==7 and query==sys.argv[3].encode()
                print('measured',flush=True)
                raw=sys.argv[4].encode()
                conn.sendall(b'OKAY'+struct.pack('<BI',1,len(raw))+raw+struct.pack('<BIB',3,1,0))
            continue
        with conn:
            if command==b'host:version':
                conn.sendall(b'OKAY00040029')
"""


class OwnershipBoundaryTests(unittest.TestCase):
    def exercise(self, mode, runtime=None, command=None, cleanup=None, native=None):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            home=Path(tmp)
            (home/'.android').mkdir()
            (home/'.android/adbkey').touch(mode=0o600)
            (home/'adb').write_bytes(b'not executable')
            if command is None:
                lease=stack.enter_context(DeviceLease('synthetic',home))
            original=subprocess.Popen
            children=[]
            endpoints=[]
            reads=[]
            def launch(argv, **kw):
                if argv[0]!='/usr/bin/sandbox-exec' or 'pass_fds' not in kw:
                    return original(argv,**kw)
                fd,=kw['pass_fds']
                with socket.fromfd(fd,socket.AF_UNIX if mode=='sealed' else socket.AF_INET,socket.SOCK_STREAM) as sock:
                    endpoints.append(sock.getsockname())
                payload=''.join(f'{b.package} {b.version} {b.sha256}\n' for b in _BUILDS)
                child=original([sys.executable,'-I','-c',PEER,str(fd),mode,_SERVICE,payload],
                               pass_fds=(fd,),stdout=subprocess.PIPE)
                stack.callback(child.stdout.close)
                children.append(child)
                wait=child.wait
                def interrupt(**options):
                    child.wait=wait
                    signal.raise_signal(signal.SIGINT)
                if mode=='wait':child.wait=interrupt
                return child
            generation=owner.ServiceGeneration
            def init():
                if mode=='released':lease.release()
                return generation()
            def peer(*args):
                reads.append(True)
                return children[-1].pid
            for name, value in [('sys.platform','darwin'),('platform.machine',lambda:'arm64'),
                                ('pwd.getpwuid',lambda uid:type('Fixture',(),{'pw_dir':tmp})),
                                ('_verify_platform',lambda *_:None),
                                ('_ADB',hashlib.sha256((home/'adb').read_bytes()).hexdigest()),
                                ('ServiceGeneration',init),('_peer',peer),('subprocess.Popen',launch)]:
                stack.enter_context(patch('workbench.owned_adb.'+name,value))
            try:
                if command:
                    self.cli_boundary(command,mode,runtime,stack,home,cleanup,native)
                    if mode in ('reserve_unknown','bad_activation','replaced_active'):
                        self.assertEqual(children,[])
                        return
                    self.assertEqual(len(children),1)
                    self.assertIsNotNone(children[0].poll())
                    if runtime is not None:
                        self.assertEqual(children[0].stdout.read().splitlines(),
                            [b'selected',b'selected']+([] if mode=='changed' else [b'measured']))
                    return
                if mode in ('measured','changed'):
                    @contextmanager
                    def bind(op,fields,finish,end):
                        self.assertEqual(fields['transport'],7)
                        self.assertEqual(fields['peer'],endpoints[0])
                        yield
                    sources=Mock(phase=bind)
                    with owner.host_owner(lease,home,time.monotonic()+15) as endpoint:
                        end=time.monotonic()+14
                        with self.assertRaisesRegex(ValueError,'owned_adb_target'):
                            with endpoint.selection('other',lambda:None,end):self.fail()
                        with patch.object(run_resource,'retained_selection') as shared:
                            scope=run_resource._selected_scope('synthetic',lease,sources,lambda:None,
                                                               end,endpoint=endpoint,runtime=runtime)
                            if mode=='changed':
                                with self.assertRaisesRegex(ValueError,'helper_build_transport_changed'):
                                    with scope:self.fail('wrong transport admitted')
                            else:
                                with scope as (check,_):
                                    self.assertEqual(check(),end)
                                with self.assertRaisesRegex(ValueError,'released'):check()
                            shared.assert_not_called()
                    self.assertIsNotNone(children[0].poll())
                    return
                if mode=='released':
                    with self.assertRaisesRegex(ValueError,'guest_lease_changed'):
                        with owner.host_owner(lease,home,time.monotonic()+3):self.fail('admitted')
                    self.assertEqual((len(children),len(reads)),(0,0))
                    return
                with self.assertRaises(KeyboardInterrupt):
                    with owner.host_owner(lease,home,time.monotonic()+3) as version:
                        self.assertEqual(version(),'0029')
                self.assertEqual(len(children),1)
                self.assertIsNotNone(children[0].poll())
                with socket.socket() as probe:
                    probe.settimeout(.3)
                    self.assertNotEqual(probe.connect_ex(endpoints[0]),0)
            finally:
                for child in children:
                    if child.poll() is None:
                        child.kill()
                        child.wait(timeout=2)

    def test_release_before_launch(self):
        self.exercise('released')

    def cli_boundary(self, command, mode, runtime, stack, home, cleanup, kernel):
        from test_driver_entry import EntryTests
        from workbench.cli import execute, fingerprint
        from local_station_fixture import Station,serve_fixture
        fixture=EntryTests()
        fixture.setUp()
        stack.callback(fixture.doCleanups)
        fixture.package=fixture.profile['package']=fixture.task['package']='com.pengyou.cloneapp'
        fixture.profile['serial']='synthetic'
        fixture.profile['runtime']['sdk']=str(home)
        if runtime is not None or mode in ('bad_activation','replaced_active'):
            # Reach the managed activation checks, not the 900s default veto.
            fixture.task['limits']={'max_seconds':60}
        if runtime is not None:
            fixture.profile['runtime'].update({k:str(getattr(runtime,k))
                                               for k in ('runtime','candidate','node','java')})
        (home/'platform-tools').mkdir()
        (home/'adb').rename(home/'platform-tools/adb')
        fixture.write()
        rule=dict(id='home',name='Home',steps=[{'expect':{'desc':'home'}}])
        rules=home/'rules'
        rules.write_text(json.dumps({'rules':[rule]}))
        old=home/'report'
        old.write_text(json.dumps(dict(schema=1,package=fixture.package,
            issues=[dict(id='one',kind='business_assertion',rule_id='home')],rule_hashes={'home':fingerprint(rule)})))
        args=fixture.args(command,extra=['--rules',str(rules)]+(
            ['--report',str(old),'--issue','one'] if command=='retest' else []))
        stack.enter_context(patch.dict(os.environ,HOME=str(home)))
        # Host fixture only: synthetic authority and attended confirmation.
        station=Station(mode)
        if mode=='sealed':
            station.peer_instance=Mock(side_effect=AssertionError('no active instance'))
            station.owns_peer=Mock(side_effect=AssertionError('no active instance'))
            def seal_bind(endpoint,sock,tid,end):
                self.assertEqual((endpoint.address[0],sock.family,tid),('sealed-unix',socket.AF_UNIX,7))
                station.endpoint=endpoint
                station.events.append('bind')
                return True
            station.bind=seal_bind
        if mode=='reserve_unknown':
            station.reserve=Mock(side_effect=OSError('reservation lost'))
            station.revoke_reservation=Mock(side_effect=OSError('revoke lost'))
        if runtime is not None or mode in ('bad_activation','replaced_active'):
            from test_station_deployment import enroll
            host=enroll(stack,home,station)
            if mode=='sealed':
                from workbench.station_runtime import ManagedStation
                from workbench import station_deployment as dep
                managed=ManagedStation(host)
                original_import=host.imported.side_effect
                host.imported.side_effect=lambda name: managed if name==dep._NAME else original_import(name)
                station.installed_on=lambda ep,sock,tid,key,c,end: station.measured_batch(c,end)
                for name in ('launch_peer','observe_android','observe_peer_exit'):
                    setattr(station,name,Mock(side_effect=AssertionError('measurement only')))
            if mode=='bad_activation':host.sign=lambda _:b'bad'
            if mode=='replaced_active':
                sign=host.sign
                def replace_active(body):
                    signature=sign(body)
                    state,=host.account.return_value.glob('*.state')
                    copy=state.with_suffix('.copy')
                    copy.write_bytes(state.read_bytes())
                    copy.chmod(0o600)
                    copy.replace(state)
                    return signature
                host.sign=replace_active
        else:
            stack.enter_context(patch('workbench.local_run_provider._installed_station',return_value=station))
        simulated=runtime is None
        if simulated:runtime=serve_fixture(station,stack)
        native=stack.enter_context(patch('workbench._mac_attended',create=True))
        if kernel:
            native.sealed_peer=kernel.sealed_peer
            native.sealed_queue=kernel.sealed_queue
        native.console_session.return_value=1
        native.perform_run_resource.side_effect=lambda choice:choice._consume()
        if simulated:stack.enter_context(patch('workbench.driver_session.verify_code'))
        for name,value in [('verify_toolchain',None),('ManagedAppium',runtime)]:
            stack.enter_context(patch('workbench.driver_session.'+name,return_value=value))
        if not simulated:http=stack.enter_context(patch('workbench.driver_session.DeadlineHTTP'))
        samples=[]
        unlink=os.unlink
        def observe_unlink(name,*a,**kw):
            if not samples and name=='core.js' and 'dir_fd' in kw:
                path,=(home/'.local/state/android-test-workbench/device-leases').glob('*.lock')
                with path.open('rb') as lock:
                    try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    except BlockingIOError:free=False
                    else:free=True
                samples.append((station.events[-2:],free))
                if cleanup=='io':raise OSError(errno.EIO,'fixture','/private/sentinel/core.js')
                if cleanup=='slow':time.sleep(.25)
            return unlink(name,*a,**kw)
        with patch('os.unlink',observe_unlink if cleanup else unlink):
            code,folder=execute(args)
        report=json.loads((folder/'report.json').read_bytes())
        if cleanup:
            self.assertEqual(report['errors'],['helper_build_transport_changed'])
            self.assertEqual(samples,[(['unbind','release'],True)])
            self.assertEqual(report['provider_release']['status'],'confirmed')
            self.assertTrue(report['cleanup_status']['quarantined'])
            self.assertNotIn('sentinel',json.dumps(report))
            private=folder.with_name(folder.name+'-driver-private')
            self.assertEqual(len(list(private.glob('reader-*.pending'))),int(cleanup=='io'))
            self.assertEqual(len(list(private.glob('reader-*/reader'))),int(cleanup=='io'))
            if cleanup=='io':
                self.assertEqual(report['cleanup_errors'],[dict(phase='reader_cleanup',
                        type='OSError',reason='reader_cleanup_failed')])
            else:self.assertFalse(report.get('cleanup_errors'))
        if mode in ('bad_activation','replaced_active'):
            self.assertEqual((code,host.activated,station.requests),(2,[],[]))
            self.assertEqual(len(host.revoked),1)
            self.assertEqual(host.revoked[0],(host.messages[0][8],host.messages[0][13],host.messages[0][14]))
            self.assertEqual(report['provider_release']['status'],'unconfirmed')
            native.perform_run_resource.assert_not_called()
            return
        if not simulated:
            self.assertEqual(host.activated,[command])
            self.assertEqual(host.messages[0][13],station.key)
        if mode=='reserve_unknown':
            self.assertEqual((code,station.requests),(2,[]))
            native.perform_run_resource.assert_not_called()
            station.revoke_reservation.assert_called_once()
            self.assertEqual(report['errors'],['driver_run_provider_closed'])
            self.assertEqual(report['provider_release']['reason'],'reservation_unknown')
            self.assertTrue(report['cleanup_status']['quarantined'])
            self.assertEqual(report['cleanup_errors'],[dict(phase='provider_revoke',
                             type='OSError',reason='driver_provider_revoke_unconfirmed')])
            return
        self.assertEqual(station.events[-2:],['unbind','release'],report['errors'])
        self.assertEqual(station.events.count('installed'),1 if mode=='changed' else 2)
        if simulated:
            self.assertEqual(code,0 if mode=='healthy' else 2,report['errors'])
            if mode=='drift':
                self.assertEqual(station.requests,[])
                return
            self.assertEqual(station.requests[0],('POST','/session'))
            if mode=='stale':
                self.assertEqual(len(station.requests),1)
            else:
                self.assertEqual(station.requests[-1],('DELETE','/session/fixture'))
                self.assertEqual(station.events[-4:],['started','terminal','unbind','release'])
            if mode!='healthy':self.assertTrue(report['cleanup_status']['quarantined'])
            else:self.assertEqual(report['validation']['coverage'][0]['status'],'passed')
            return
        self.assertEqual(code,2)
        errors=json.loads((folder/'report.json').read_bytes())['errors']
        self.assertEqual(errors,['driver_downstream_transport_unbound' if mode=='sealed'
                                 else 'helper_build_transport_changed' if mode=='changed'
                                 else 'driver_owned_endpoint_policy_unsupported'])
        http.assert_not_called()

    @unittest.skipUnless(Path('/usr/bin/openssl').is_file(),'host signature verifier')
    def test_invalid_activation_before_presence_or_transport(self):
        for command in ('run','retest'):
            for mode in ('bad_activation','replaced_active'):
                with self.subTest(command=command,mode=mode):
                    self.exercise(mode,command=command)

    def test_official_entry_with_local_coordinator(self):
        for command in ('run','retest'):
            for mode in ('healthy','drift','stale','lost_exit','reserve_unknown'):
                with self.subTest(command=command,mode=mode):self.exercise(mode,command=command)

    @unittest.skipUnless(sys.platform=='darwin' and os.getenv('WB_HOST_DRIVER_CANDIDATE'),
                         'requires pinned host dependencies and Darwin sandbox')
    def test_real_appium_shell_in_child_on_private_fixture_transport(self):
        runtime=SimpleNamespace(runtime=Path(os.environ['WB_HOST_DRIVER_RUNTIME']).resolve(),
                                candidate=Path(os.environ['WB_HOST_DRIVER_CANDIDATE']).resolve(),
                                node=Path(shutil.which('node')).resolve())
        for mode in ('measured','changed'):
            with self.subTest(mode=mode):
                self.exercise(mode,runtime)

    @unittest.skipUnless(sys.platform=='darwin' and os.getenv('WB_HOST_DRIVER_CANDIDATE'),
                         'requires pinned host dependencies and Darwin sandbox')
    def test_detached_reader_core_in_both_entries(self):
        from test_driver_candidate import builder
        from workbench.driver_runtime import ManagedAppium, RuntimeMismatch, verify_code, _verify_reader_core
        root=Path(os.environ['WB_HOST_DRIVER_RUNTIME']).resolve()
        with tempfile.TemporaryDirectory() as d:
            core=Path(d)/'candidate'
            builder.build(root/'node_modules/appium-uiautomator2-driver',core,route_a=True)
            runtime=ManagedAppium(root,os.environ['WB_HOST_DRIVER_CANDIDATE'],
                                   shutil.which('node'),Path(d)/'unused',d,d)
            with self.assertRaisesRegex(RuntimeMismatch,'runtime_code_drift'):
                verify_code(root,core,runtime.node)
            with patch.object(runtime,'measurement_runtime',wraps=runtime.measurement_runtime) as prepare:
                for mode in ('measured','changed'):
                    for command in ('run','retest'):
                        with self.subTest(mode=mode,command=command):
                            self.exercise(mode,runtime,command)
                self.assertEqual(prepare.call_count,4)
            self.assertIsNone(runtime.process)
            peer=core/'build/lib/uiautomator2-server/owned-peer.js'
            peer.write_bytes(peer.read_bytes()+b' ')
            with self.assertRaisesRegex(RuntimeMismatch,'runtime_reader_core_drift'):
                _verify_reader_core(root,core)

    @unittest.skipUnless(sys.platform=='darwin' and os.getenv('WB_HOST_DRIVER_CANDIDATE'),
                         'requires pinned host dependencies and Darwin sandbox')
    def test_cli_after_release_reader_cleanup(self):
        from workbench.driver_runtime import ManagedAppium
        with tempfile.TemporaryDirectory() as d:
            runtime=ManagedAppium(os.environ['WB_HOST_DRIVER_RUNTIME'],os.environ['WB_HOST_DRIVER_CANDIDATE'],
                                  shutil.which('node'),Path(d)/'unused',d,d)
            for fault in ('io','slow'):
                for command in ('run','retest'):
                    with self.subTest(command=command,fault=fault):
                        self.exercise('changed',runtime,command,fault)

    def test_interrupt_wait_reaps_foreground_and_listener(self):
        self.exercise('wait')

    def test_two_connections_one_private_listener_no_shared_fallback(self):
        for case in ('measured','changed'):
            with self.subTest(case=case):self.exercise(case)
