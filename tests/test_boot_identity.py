"""Offline process and stream models only. No service, enrollment or signing."""
from pathlib import Path
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from workbench import deployment_identity as ids, station_deployment as dep
from workbench import custody_receiver as receiver, station_exchange as client
from workbench.guest_baseline import ServiceGeneration
from workbench.owner_activation import Boot, retain
from workbench.run_helper_builds import _read


class BootTests(unittest.TestCase):
    def setUp(self):
        self.end=time.monotonic()+7
        self.policy=('1'*64,'2'*64)
        self.enterContext(patch.object(dep,'_RELEASE_POLICY',frozenset([self.policy])))
        self.final=ids.Identity('a'*64,9,self.policy,(),(),(),(),())
        self.boot=Boot(self.final,b'',self.end)
        self.gate=ServiceGeneration()

    def activate(self):
        with patch.object(dep,'_verify') as check:
            self.boot.approve(b'')
            self.assertEqual(check.call_args.args[1],self.boot.body)

    def test_inactive_new_boot_consumption_and_cancel(self):
        with self.assertRaises(ValueError):self.boot.check(self.end)
        self.activate()
        other=Boot(self.final,b'',self.end)
        self.assertNotEqual(other.id,self.boot.id)
        with self.assertRaises(ValueError):other.check(self.end)
        with self.assertRaises(ValueError):self.boot.approve(b'')
        self.boot.close(self.end)
        self.assertEqual(self.boot.state,'closing')
        self.assertFalse(self.boot.confirmed.is_set())
        with self.assertRaises(ValueError):self.boot.check(self.end)
        with patch.object(dep,'_verify',side_effect=ValueError):
            with self.assertRaises(ValueError):other.approve(b'')
        with self.assertRaises(ValueError):other.check(self.end)

    def register(self):
        self.activate()
        a,b=socket.socketpair()
        with a,b:
            a.sendall(self.boot.register(a,b'intent',self.end))
            retain(b,b'intent',self.gate,self.final,self.end)

    def test_one_transcript_then_same_sender_stop(self):
        self.activate()
        a,b=socket.socketpair()
        seen=[]
        def echo_for_transport_only(digest,limit):
            seen.append(digest)
            return digest*4
        with a,b:
            a.sendall(self.boot.register(a,b'intent',self.end,authorize=echo_for_transport_only))
            nonce,post=retain(b,b'intent',self.gate,self.final,self.end)
            import hashlib
            msg=(hashlib.sha256(b'intent').digest()+bytes.fromhex(self.final.digest)
                 +struct.pack('!Q',9)+nonce+bytes(32)+bytes([4])+bytes(64))
            reply=bytes(32)+bytes([4])+b'x'*64
            digest=hashlib.sha256(b'workbench/carrier/1:mac:observer'+msg+reply).digest()
            self.assertEqual(post(msg,reply,self.end),digest*4)
            with self.assertRaises(ValueError):post(msg,reply,self.end)
            self.assertEqual(seen,[digest])
            self.boot.close(self.end)
            self.assertTrue(self.boot.confirmed.is_set())
            with self.assertRaises(ValueError):self.gate.check_live()

    def test_drain_before_receipt(self):
        self.register()
        with self.gate.sending(self.end):
            worker=threading.Thread(target=self.boot.close,args=(self.end,))
            worker.start()
            self.assertTrue(self.gate._revoked.wait(1))
            self.assertFalse(self.boot.confirmed.is_set())
        worker.join(1)
        self.assertTrue(self.boot.confirmed.is_set())
        self.assertEqual(self.boot.state,'closed')
        with self.assertRaises(ValueError):
            with self.gate.sending(self.end):self.fail('send after closure')

    def test_channel_loss_closes_gate_without_confirmation(self):
        self.register()
        self.boot.sender.shutdown(socket.SHUT_RDWR)
        self.assertTrue(self.gate._revoked.wait(1))
        self.boot.watch.join(1)
        self.assertFalse(self.boot.confirmed.is_set())

    def test_wrong_receipt_does_not_confirm(self):
        self.activate()
        a,b=socket.socketpair()
        with a,b:
            self.boot.register(a,b'intent',self.end)
            b.sendall(b'DONE'+self.boot.tag+bytes(32))
            self.boot.watch.join(1)
            self.assertFalse(self.boot.confirmed.is_set())

    def test_owner_and_sender_are_different_processes(self):
        self.activate()
        a,b=socket.socketpair()
        code="""
import socket,sys,time
from types import SimpleNamespace
from workbench.owner_activation import retain
from workbench.guest_baseline import ServiceGeneration
gate=ServiceGeneration()
end=time.monotonic()+3
with socket.socket(fileno=int(sys.argv[1])) as peer:
    retain(peer,b'intent',gate,SimpleNamespace(current=lambda end:None),end)
with gate.sending(end):
    print('admitted',flush=True)
assert gate._revoked.wait(2)
try:
    with gate.sending(end):raise AssertionError('sent after fence')
except Exception as error:
    assert str(error)=='guest_service_changed'
assert sys.stdin.readline()=='confirmed\\n'
"""
        with a,b:
            a.sendall(self.boot.register(a,b'intent',self.end))
            with subprocess.Popen([sys.executable,'-B','-c',code,str(b.fileno())],
                    pass_fds=(b.fileno(),),stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                    text=True) as child:
                b.close()
                self.assertEqual(child.stdout.readline().strip(),'admitted')
                self.boot.close(self.end)
                self.assertTrue(self.boot.confirmed.is_set())
                child.communicate('confirmed\n',timeout=3)
                self.assertEqual(child.returncode,0)

    def test_withdrawn_activation_is_not_restored(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'response'
            path.write_bytes(b'fixture')
            self.boot.approval=path,ids._stamp(path)
            self.register()
            path.unlink()
            self.assertTrue(self.gate._revoked.wait(1))
            self.assertTrue(self.boot.confirmed.wait(1))
            path.write_bytes(b'fixture')
            with self.assertRaises(ValueError):self.boot.check(self.end)

    def test_registration_binds_manifest(self):
        for match in (True,False):
            a,b=socket.socketpair()
            with a,b:
                frame=client._frame(0,b'ordinary',None,self.end)
                a.sendall(b'WBC2'+frame[4:17]+bytes.fromhex(self.final.digest if match else 'f'*64)+frame[17:])
                a.shutdown(socket.SHUT_WR)
                if match:self.assertEqual(receiver._request(b,self.end,self.final)[2],b'ordinary')
                else:
                    with self.assertRaises(ValueError):receiver._request(b,self.end,self.final)

    def test_manifest_binds_both_roles_and_local_files(self):
        # Replace only OS image verification and cryptography. No key material.
        from types import SimpleNamespace
        root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        release,public=b'release',b'issuer'
        scope=dep._sha(dep._encode([*dep._DOMAIN,dep._sha(public),'1'*64,'fixture']))
        policy=(dep._sha(release),scope)
        uid=os.geteuid()
        rows=[[b.package,str(i+1)*64,'9'*64] for i,b in enumerate(ids._BUILDS)]
        rows.append(['workbench.diagnostics.observer','4'*64,'9'*64])
        rows[2][1:]=[ids._BUILDS[2].sha256,ids._BUILDS[2].artifact_signer]
        images=[[name,str(i+1)*64,'a'*40] for i,name in enumerate(ids._IMAGES)]
        args=policy,release,public,'1'*64,'fixture',uid,'listener','run','f'*64,self.end
        payload=dep._encode(dict(schema='workbench.deployment-inputs/2',epoch=7,
            policy=list(policy),issuer=dep._sha(public),resource='1'*64,grant='fixture',uid=uid,
            listener='listener',journal=str(root/'journal'),command='run',intent='f'*64,
            limit=42,key_ref_digest=dep._sha(b'tag'),mac=images,android=rows,
            runtime=[b.sha256 for b in ids._BUILDS]))
        for name in ids._FILES:
            path=root/name
            path.write_bytes(payload if name=='deployment.json' else b'fixture')
            path.chmod(0o600)
        self.enterContext(patch.object(dep,'_RELEASE_POLICY',{policy}))
        self.enterContext(patch.object(dep,'_verify'))
        self.enterContext(patch.object(dep,'_key_identity',side_effect=lambda data,end:data))
        self.enterContext(patch('workbench.mac_guest_preflight._mapped_image',return_value=os.getpid()))
        self.enterContext(patch.object(ids,'image',side_effect=lambda p,end:images[ids._IMAGES.index(p.name)]))
        results=[]
        for index,owner in enumerate((None,(b'tag',42,str(root/'journal')))):
            system=SimpleNamespace(executable=str(root/ids._IMAGES[index]),platform='darwin',
                                   flags=SimpleNamespace(isolated=True,no_site=True))
            with patch.object(ids,'sys',system):
                results.append(ids.verified(*args,owner=owner))
                with self.assertRaises(ValueError):
                    ids.verified(*args[:-2],'e'*64,self.end,owner=owner)
        self.assertEqual(results[0],results[1])
        replacement=root/'replacement'
        replacement.write_bytes(b'fixture')
        replacement.replace(root/ids._IMAGES[1])
        for final in results:
            with self.assertRaises(ValueError):final.current(self.end)

    def test_custom_pair_not_stock(self):
        rows=[[b.package,str(i+1)*64,'9'*64] for i,b in enumerate(ids._BUILDS)]
        rows.append(['workbench.diagnostics.observer','4'*64,'9'*64])
        rows[2][1:]=[ids._BUILDS[2].sha256,ids._BUILDS[2].artifact_signer]
        approved=ids.android_set(rows)
        for builds in (approved,ids._BUILDS):
            raw=''.join(f'{b.package} {b.version} {b.sha256}\n' for b in builds).encode()
            a,b=socket.socketpair()
            with a,b:
                a.sendall(struct.pack('<BI',1,len(raw))+raw+struct.pack('<BI',3,1)+b'\0')
                a.shutdown(socket.SHUT_WR)
                if builds==approved:self.assertEqual(_read(b,self.end,approved),(approved,raw))
                else:
                    with self.assertRaises(ValueError):_read(b,self.end,approved)
