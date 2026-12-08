"""Real socket frames and flock; the ADB server/guest replies are synthetic."""
import socket
import struct
import tempfile
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch

from workbench.device_lease import DeviceLease, LeaseBlocked
from workbench.driver_session import owned_session
from workbench.helper_admission import PACKAGES
from workbench.guest_baseline import ServiceGeneration


class BaselineTests(unittest.TestCase):
    def scenario(self, name, error, expected_reads):
        commands=[]; workers=[]; errors=[]
        generation=ServiceGeneration()
        after_revoke=[]
        runner=f'instrumentation:{PACKAGES[1]}/androidx.test.runner.AndroidJUnitRunner (target={PACKAGES[0]})'
        def make_socket(timeout):
            client,peer=socket.socketpair()
            if name=='revoked-open':
                generation.revoke()
                def drain():
                    with peer:
                        peer.settimeout(2)
                        after_revoke.append(peer.recv(128))
                t=threading.Thread(target=drain,daemon=True);workers.append(t);t.start()
                return client
            def serve():
                try:
                    with peer, peer.makefile('rb') as r:
                        peer.settimeout(2)
                        def service(): return r.read(int(r.read(4),16)).decode('ascii')
                        self.assertEqual(service(),'host:tport:serial:fixture')
                        peer.sendall(b'OKAY'+struct.pack('=Q',17))
                        command=service(); commands.append(command)
                        index=len(commands)-1
                        self.assertEqual(command,'shell,v2,raw:'+(
                            'pm list instrumentation '+PACKAGES[0] if index==0 else 'pidof '+PACKAGES[index-1]))
                        if name=='offline':peer.sendall(b'FAIL');return
                        if name=='truncated':peer.sendall(b'OKAY\x01');return
                        code,out= (0, runner if name!='runner' else 'other') if index==0 else (1,'')
                        if index==3 and name=='settings':code,out=0,'12345'
                        if index==1 and name=='denied':code,out=1,'Permission denied'
                        raw=out.encode(); peer.sendall(b'OKAY'+struct.pack('<BI',1,len(raw))+raw+
                                                     struct.pack('<BIB',3,1,code))
                except Exception as exc:errors.append(exc)
            t=threading.Thread(target=serve,daemon=True);workers.append(t);t.start()
            return client

        with tempfile.TemporaryDirectory() as tmp, ExitStack() as patches:
            root=Path(tmp); locks=root/'leases'; journal=Mock()
            def claim(lease,deadline):
                with self.assertRaises(LeaseBlocked):
                    with DeviceLease('fixture',locks):self.fail('not exclusive')
                fields=('fixture',('other' if name=='wrong-binding' else lease.verification_key),17,make_socket)
                return fields if name=='no-generation' else (*fields,generation)
            broker=Mock(); broker.claim.side_effect=claim
            for target in ('verify_code','verify_toolchain'):
                patches.enter_context(patch('workbench.driver_session.'+target))
            patches.enter_context(patch('workbench.driver_session.DeviceLease',
                                        side_effect=lambda s:DeviceLease(s,locks)))
            service=patches.enter_context(patch('workbench.driver_session.ManagedAppium'))
            if name=='identity-only':
                patches.enter_context(patch('workbench.driver_session.verify_preinstalled_helpers'))
            profile=dict(serial='fixture',package='fixture.app',activity='.Main',system_port=8297,
                runtime={k:tmp for k in ('runtime','candidate','sdk','node','java')})
            with self.assertRaisesRegex(ValueError,error):
                with owned_session(profile,dict(max_seconds=2,max_actions=1),root,journal,guest_transport=broker):
                    self.fail('observation admitted a session')
            service.assert_not_called()
            with self.assertRaisesRegex(LeaseBlocked,'quarantined'):
                with DeviceLease('fixture',locks):self.fail('unknown state released')
            for t in workers:t.join(3);self.assertFalse(t.is_alive())
            if errors:raise errors[0]
            if name=='revoked-open':self.assertEqual(after_revoke,[b''])
            self.assertEqual(len(commands),expected_reads)
            if expected_reads==4:
                facts=journal.append.call_args.kwargs['packages']
                self.assertEqual(facts[PACKAGES[2]],'present_owner_unknown' if name=='settings' else 'no_pid_reported')
                self.assertNotIn('12345',str(facts))
            else:journal.append.assert_not_called()

    def test_baseline_and_failures(self):
        cases=[('settings','preexisting_owner_unknown',4),('quiet','live_verifier_unavailable',4),
               ('identity-only','launch_ownership_unverified',4),('wrong-binding','transport_binding',0),
               ('revoked-open','service_changed',0),('no-generation','generation_required',0),
               ('offline','service_unavailable',1),('truncated','protocol_truncated',1),
               ('runner','runner_unconfirmed',1),('denied','pid_query_unconfirmed',2)]
        for case in cases:
            with self.subTest(case=case):self.scenario(*case)
