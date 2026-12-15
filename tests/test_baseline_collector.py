"""Local-only inventory and reader contracts. No Boot or device operations."""
from contextlib import ExitStack
from dataclasses import replace
import os
from pathlib import Path
import socket
import struct
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from scripts import baseline_collector as bc
from scripts.review_current_baseline import Binding, ROLES
from workbench import deployment_identity as ids
from workbench import station_deployment as dep
from workbench.device_lease import DeviceLease, LeaseBlocked
from workbench.guest_baseline import ServiceGeneration
from workbench.local_operator import FIRST_PREFIX


class CollectorTests(unittest.TestCase):
    def test_file_batches_stop_at_original_cutoff(self):
        for stage in ('launcher','commit','initial_stamps','current'):
            for delta in (0.,.001):
                with self.subTest(stage=stage,delta=delta):
                    self.exercise(stage,delta)

    def test_file_batches_legacy_and_timely(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths=tuple(Path(tmp)/name for name in ids._FILES)
            for p in paths:p.touch(mode=0o600)
            policy=('a'*64,'b'*64)
            final=bc.Identity('c'*64,1,policy,(),(),(),paths,tuple(map(ids._stamp,paths)))
            with patch.object(dep,'_release_paths',return_value=paths[:2]), \
                 patch.object(dep,'_RELEASE_POLICY',{policy}):
                legacy=dep._files()
                self.assertEqual(len(legacy),2)
                self.assertEqual(dep._files(time.monotonic()+1),legacy)
                final.current(None)
                final.current(time.monotonic()+1)

    def test_host_image_stops_before_release_read_at_cutoff(self):
        clock=[100.]
        def measure(end):
            self.assertEqual(end,101.)
            clock[0]=end
            return 'a'*64
        with patch.object(time,'monotonic',side_effect=lambda:clock[0]), \
             patch.object(dep,'_files',return_value=()), \
             patch.object(dep,'_image',side_effect=measure) as image, \
             patch.object(dep,'_builtin') as release:
            with self.assertRaises(ValueError):dep._enrollment(101.)
            image.assert_called_once_with(101.)
            release.assert_not_called()

    def test_load_shared_cutoff_and_legacy_caps(self):
        from workbench import deployment_identity as ids, software_boot as sw
        profile=dict(serial='fixture',authorization_ref='test',_invocation={'command':'run'},
                     schema='android-ui-device/1',package=dep._DOMAIN[-2],
                     data_scope='read_only',_task_digest='a'*64)
        policy=('b'*64,'c'*64)
        release=dep._ReleaseGeneration((),(b'',))
        final=bc.Identity('d'*64,1,policy,(),(),(),(),())
        chain=['enrollment','software','identity','commit','current']
        for stop in [*chain,'healthy','legacy']:
            with self.subTest(stop=stop), ExitStack() as stack:
                clock=[100.]
                seen=[]
                def step(name,end,value=None):
                    seen.append((name,end))
                    if name==stop:clock[0]=101.
                    return value
                enrollment=(dep._sha(b'fixture'),'test',b'','','',policy,release,None)
                for obj,key,fn in [
                    (time,'monotonic',lambda:clock[0]),(dep,'_RELEASE_POLICY',{policy}),
                    (dep,'_enrollment',lambda end:step('enrollment',end,enrollment)),
                    (sw,'enrolled',lambda *args:step('software',args[-1])),
                    (ids,'for_host',lambda *args:step('identity',args[-1],final)),
                    (dep._ReleaseGeneration,'commit',lambda self,end:step('commit',end)),
                    (bc.Identity,'current',lambda self,end:step('current',end))]:
                    stack.enter_context(patch.object(obj,key,fn))
                if stop in chain:
                    with self.assertRaisesRegex(ValueError,'driver_station_enrollment_unverified'):
                        dep.load(profile,end=101.)
                    self.assertEqual(seen,[(k,101.) for k in chain[:chain.index(stop)+1]])
                else:
                    plan=dep.load(profile) if stop=='legacy' else dep.load(profile,end=101.)
                    self.assertIs(plan.final,final)
                    caps=[None,102.,110.,None,None] if stop=='legacy' else [101.]*5
                    self.assertEqual(seen,list(zip(chain,caps)))

    def exercise(self,fault,delta=None):
        with ExitStack() as stack:
            root=Path(stack.enter_context(tempfile.TemporaryDirectory()))
            lease=DeviceLease('fixture',root)
            with lease:pass
            state=next(root.glob('*.state'))
            original=(state.stat().st_ino,state.read_bytes())
            policy=('a'*64,'b'*64)
            bound=Binding(lease.key,'c'*64,12,4,(10001,10002,10003,10004),
                          ('d'*64,),('e'*64,))
            final=bc.Identity(bound.deployment,1,policy,(),(),(),(),())
            commit=dep._ReleaseGeneration.commit
            grant=FIRST_PREFIX+'f'*64
            plan=dep._Deployment(None,lease.key,grant,b'',(),policy,dep._ReleaseGeneration((),()),
                                 'run','intent',os.getpid(),final=final,initial_only=True)
            for mod,name,value in [
                (bc,'source',lambda *a,**k:(lease.key,None,grant)),
                (bc,'inputs',lambda *a:({'serial':'fixture'},'intent')),
                (dep,'load',lambda profile,*,end:plan),(dep,'_RELEASE_POLICY',{policy}),
                (dep._ReleaseGeneration,'commit',lambda self,end:None),
                (bc,'operator_root',lambda:root)]:
                stack.enter_context(patch.object(mod,name,value))
            owners=[bc.Inventory(key,kind,lease.key,4,threading.Lock(),ServiceGeneration(),set())
                    for kind,key in [('sessions','d'*64),('forwards','e'*64)]]
            if fault=='session':owners[0].outstanding.add('pending')
            if fault=='forward':owners[1].outstanding.add('unknown')
            if fault=='omitted':owners.pop()
            if fault=='withdrawn':owners[0].lifetime.revoke()
            if fault=='busy':owners[1].admission.acquire()
            gen=ServiceGeneration()
            streams=[]
            replies=[]
            workers=[]
            def reply(peer):
                peer.settimeout(2)
                request=peer.recv(36,socket.MSG_WAITALL)
                if not request:return
                replies.append(request)
                if not all(o.admission.locked() for o in owners):return
                if fault=='no_reply':return
                wire=b'WBIR'+(bytes(32) if fault=='stale' else request[4:])
                raw=''.join(f'{name} {uid} 20 (NONEXISTENT)\n'
                            for name,uid in zip(ROLES,bound.uids)).encode()
                peer.sendall(wire+struct.pack('<BI',1,len(raw))+raw+struct.pack('<BIB',3,1,0))
                peer.shutdown(socket.SHUT_WR)
            for _ in range(2):
                left,right=socket.socketpair()
                streams.append(stack.enter_context(left))
                stack.enter_context(right)
                worker=threading.Thread(target=reply,args=(right,))
                workers.append(worker)
                worker.start()
                stack.callback(worker.join,3)
            def run():
                end=time.monotonic()+(.05 if fault in ('busy','no_reply') else 1)
                if delta is not None:
                    paths=tuple(root/name for name in ids._FILES)
                    for p in paths:p.touch(mode=0o600)
                    stamps=tuple(map(ids._stamp,paths))
                    stack.enter_context(patch.object(dep,'_release_paths',return_value=paths[:2]))
                    release=dep._ReleaseGeneration(dep._files(),())
                    module=stack.enter_context(patch.object(dep,'_builtin'))
                    module.return_value.approval.return_value=()
                    original_stat=Path.lstat
                    def timed_stat(path):
                        result=original_stat(path)
                        if path in paths:
                            examined.append(path)
                            if len(examined)==1:
                                stack.enter_context(patch.object(time,'monotonic',return_value=end+delta))
                        return result
                    stack.enter_context(patch.object(Path,'lstat',timed_stat))
                    if fault=='commit':
                        stack.enter_context(patch.object(dep._ReleaseGeneration,'commit',commit))
                    def load(profile,*,end):
                        if fault=='launcher':return dep._launcher(end)
                        if fault=='commit':return replace(plan,release=release)
                        if fault=='initial_stamps':ids._stamps(paths,end)
                        return replace(plan,final=replace(final,paths=paths,stamps=stamps))
                    stack.enter_context(patch.object(dep,'load',load))
                if fault=='expired_load':
                    def late(profile,**kwargs):
                        self.assertEqual(kwargs,dict(end=end))
                        stack.enter_context(patch.object(time,'monotonic',return_value=end))
                        return plan
                    stack.enter_context(patch.object(dep,'load',late))
                    stack.enter_context(patch.object(bc,'operator_root',side_effect=AssertionError))
                return bc.collect((),(),bound,gen,owners,tuple(streams),end)
            examined=[]
            if fault:
                with self.assertRaises((ValueError,TimeoutError)):run()
                if delta is not None:self.assertEqual(examined,[root/ids._FILES[0]])
                if delta is not None or fault in ('session','forward','omitted','withdrawn','busy','expired_load'):
                    for worker in workers:
                        worker.join(1)
                        self.assertFalse(worker.is_alive())
                    self.assertFalse(replies)
            else:
                self.assertEqual(run(),'current_idle_observed_quarantine_retained')
                self.assertEqual(len(set(replies)),2)
                self.assertTrue(all(len(x)==36 and x[:4]==b'WBIQ' for x in replies))
            self.assertTrue(all(s.fileno()==-1 for s in streams))
            if fault=='busy':owners[1].admission.release()
            self.assertFalse(any(o.admission.locked() for o in owners))
            self.assertEqual((state.stat().st_ino,state.read_bytes()),original)
            with self.assertRaisesRegex(LeaseBlocked,'device_quarantined'):
                lease.inspect_prior_state()

    def test_scoped_reader_and_live_inventories(self):
        for fault in (None,'session','forward','omitted','withdrawn','busy','stale','no_reply','expired_load'):
            with self.subTest(fault=fault):self.exercise(fault)
