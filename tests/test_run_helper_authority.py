"""Synthetic coordinator on a private stream, real framing and durable lease."""
import json
import socket
import struct
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace

from workbench.device_lease import DeviceLease, LeaseBlocked
from workbench.guest_baseline import ServiceGeneration
from workbench.helper_admission import verify_preinstalled_helpers
from workbench.run_helper_builds import Measurement, _BUILDS
from workbench.run_provider_channel import RunProviderChannel


class AuthorityTests(unittest.TestCase):
    def exercise(self, fault, builds=_BUILDS):
        with tempfile.TemporaryDirectory() as tmp, DeviceLease('fixture',tmp) as lease:
            a,b=socket.socketpair()
            endpoint=SimpleNamespace(address=('127.0.0.1',41677),generation=ServiceGeneration())
            channel=RunProviderChannel(a)
            requests=[]
            reads=[]
            errors=[]
            def serve():
                try:
                    b.settimeout(3)
                    with b.makefile('rb') as stream:
                        for phase in ('before','after'):
                            head=stream.read(4)
                            if not head:
                                return
                            n,=struct.unpack('!I',head)
                            seq,op,scope=json.loads(stream.read(n))
                            self.assertEqual(op,'helper_authority')
                            self.assertEqual(scope['phase'],phase)
                            self.assertEqual(scope['transport'],str(2**64-1))
                            self.assertEqual(scope['peer'],list(endpoint.address))
                            self.assertEqual(scope['resource'],lease.key)
                            self.assertEqual(scope['lease'],lease.verification_key)
                            requests.append(scope)
                            grant='fixture-grant'
                            components={r.package:dict(version_code=r.version,
                                signer_sha256=r.artifact_signer,installed_apk_sha256s=[r.sha256],
                                authorization_ref=grant) for r in builds}
                            test=components[_BUILDS[1].package]
                            if fault=='split':test['installed_apk_sha256s'].append('a'*64)
                            if fault=='wrong-first':test['version_code']=False
                            if fault=='wrong-second' and phase=='after':test['version_code']=0.0
                            if fault=='missing':del components[_BUILDS[2].package]
                            if fault=='signature':test['signer_sha256']='b'*64
                            if fault=='late-signer' and phase=='after':
                                components[_BUILDS[2].package]['signer_sha256']='f'*64
                            if fault=='late-split' and phase=='after':
                                components[_BUILDS[0].package]['installed_apk_sha256s'].append('a'*64)
                            if fault=='stale' and phase=='after':scope=requests[0]
                            if fault=='transport':scope['transport']='7'
                            if fault=='user':scope['user']=False
                            if fault=='other':grant='other'
                            payload=dict(scope=scope,authorization_ref=grant,components=components)
                            raw=json.dumps([seq,op,payload]).encode()
                            if fault=='duplicate':
                                raw=raw.replace(b'"scope":',b'"scope":null,"scope":')
                            b.sendall(struct.pack('!I',len(raw))+raw)
                except BaseException as exc:
                    errors.append(exc)
            def measure(limit):
                reads.append(limit)
                return Measurement(builds,ServiceGeneration() if fault=='generation'
                                   else endpoint.generation,limit)
            def verify():
                return verify_preinstalled_helpers(channel,lease=lease,endpoint=endpoint,
                    transport=2**64-1,check=lambda limit:self.assertLess(time.monotonic(),limit),
                    end=time.monotonic()+5,measure=measure,authorization='fixture-grant')
            worker=threading.Thread(target=serve)
            with a,b:
                worker.start()
                try:
                    if fault=='healthy':
                        self.assertEqual(verify().builds,builds)
                        self.assertNotEqual(requests[0]['nonce'],requests[1]['nonce'])
                    else:
                        with self.assertRaises(ValueError):
                            verify()
                    with self.assertRaises(LeaseBlocked):
                        verify()
                finally:
                    a.close()
                    worker.join(4)
                self.assertFalse(worker.is_alive())
                if errors:raise errors[0]
                two=fault in ('healthy','wrong-second','stale','late-signer','late-split')
                self.assertEqual(len(reads),int(two or fault=='generation'))
                self.assertEqual(len(requests),2 if two else 1)

    def test_selected_deployment_two_inventories(self):
        from unittest.mock import patch
        from workbench import deployment_identity as ids
        rows=[[b.package,str(i+1)*64,'9'*64] for i,b in enumerate(_BUILDS)]
        rows.append(['workbench.diagnostics.observer','4'*64,'9'*64])
        rows[2][1:]=[_BUILDS[2].sha256,_BUILDS[2].artifact_signer]
        final=ids.Identity('a'*64,1,('fixture',),(),ids.android_set(rows),(),(),())
        with patch.object(ids.dep,'_RELEASE_POLICY',{final.policy}), \
             patch.object(ids,'selected_identity',return_value=final):
            for fault in ('healthy','late-signer','late-split','signature'):
                with self.subTest(fault=fault):self.exercise(fault,final.builds)

    def test_two_independent_reads_and_single_measurement(self):
        for fault in ('healthy','wrong-first','wrong-second','stale','transport','other',
                      'signature','generation','user','missing','split','duplicate','late-signer','late-split'):
            with self.subTest(fault=fault):
                self.exercise(fault)
