"""Local-only inventory and reader contracts. No Boot or device operations."""
from contextlib import ExitStack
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
from workbench import station_deployment as dep
from workbench.device_lease import DeviceLease, LeaseBlocked
from workbench.guest_baseline import ServiceGeneration
from workbench.local_operator import FIRST_PREFIX


class CollectorTests(unittest.TestCase):
    def exercise(self,fault):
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
            grant=FIRST_PREFIX+'f'*64
            plan=dep._Deployment(None,lease.key,grant,b'',(),policy,dep._ReleaseGeneration((),()),
                                 'run','intent',os.getpid(),final=final,initial_only=True)
            for mod,name,value in [
                (bc,'source',lambda *a,**k:(lease.key,None,grant)),
                (bc,'inputs',lambda *a:({'serial':'fixture'},'intent')),
                (dep,'load',lambda profile:plan),(dep,'_RELEASE_POLICY',{policy}),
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
            def reply(peer):
                peer.settimeout(2)
                request=peer.recv(36,socket.MSG_WAITALL)
                if not request:return
                if not all(o.admission.locked() for o in owners):return
                replies.append(request)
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
                worker.start()
                stack.callback(worker.join,3)
            def run():
                return bc.collect((),(),bound,gen,owners,tuple(streams),
                                  time.monotonic()+(.05 if fault in ('busy','no_reply') else 1))
            if fault:
                with self.assertRaises((ValueError,TimeoutError)):run()
                if fault in ('session','forward','omitted','withdrawn','busy'):self.assertFalse(replies)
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
        for fault in (None,'session','forward','omitted','withdrawn','busy','stale','no_reply'):
            with self.subTest(fault=fault):self.exercise(fault)
