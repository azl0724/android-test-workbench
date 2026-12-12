import tempfile
import time
import unittest
import socket
from types import SimpleNamespace
from unittest.mock import Mock
from unittest.mock import patch

from local_station_fixture import Station
from workbench.device_lease import DeviceLease
from workbench.helper_admission import prepare_run_channel
from workbench.local_run_provider import Coordinator, serve_run
from workbench.guest_baseline import ServiceGeneration
from workbench.driver_errors import Halt
from workbench.ui_http import DeadlineHTTP


class LocalProviderTests(unittest.TestCase):
    def setUp(self):
        self.profile=dict(serial='synthetic',package='com.pengyou.cloneapp',
                          authorization_ref='fixture-grant')
        self.station=Station('healthy')

    def test_profile_does_not_enroll_or_select_another_station(self):
        with self.assertRaisesRegex(ValueError,'helper_live_verifier_unavailable'):
            prepare_run_channel(dict(self.profile,station=self.station,authenticated=True))
        with patch('workbench.local_run_provider._installed_station',return_value=self.station):
            for change in (dict(serial='other'), dict(authorization_ref='other')):
                with self.assertRaisesRegex(ValueError,'coordinator_binding'):
                    prepare_run_channel({**self.profile,**change})
        self.assertEqual(self.station.events,[])

    def test_reservation_unknown_and_revoke_failure_keep_primary(self):
        for lost in (False,True):
            station=Station('healthy')
            station.reserve=Mock(side_effect=OSError('lost'))
            station.revoke_reservation=Mock(return_value=not lost)
            with patch('workbench.local_run_provider._installed_station',return_value=station):
                plan=prepare_run_channel(self.profile)
            with tempfile.TemporaryDirectory() as tmp, DeviceLease('synthetic',tmp) as lease:
                end=time.monotonic()+3
                with self.assertRaisesRegex(ValueError,'provider_closed') as caught:
                    with serve_run(plan,lease,end) as client:
                        with client.phase('reserve',dict(resource=lease.key,lease=lease.verification_key),
                                          'release',end):
                            self.fail('ambiguous reservation handed off')
                station.revoke_reservation.assert_called_once_with(lease.key,lease.verification_key,end)
                self.assertEqual(caught.exception.driver_provider_release['status'],'unconfirmed')
                details=getattr(caught.exception,'driver_cleanup_errors',[])
                self.assertEqual([r['phase'] for r in details],['provider_revoke'] if lost else [])

    def test_revoke_failure_preserves_first(self):
        self.station.revoke=Mock(side_effect=OSError('cleanup'))
        with patch('workbench.local_run_provider._installed_station',return_value=self.station):
            plan=prepare_run_channel(self.profile)
        with tempfile.TemporaryDirectory() as tmp, DeviceLease('synthetic',tmp) as lease:
            end=time.monotonic()+3
            with self.assertRaisesRegex(ValueError,'work_first') as caught:
                with serve_run(plan,lease,end) as client:
                    client.exchange('reserve',dict(resource=lease.key,lease=lease.verification_key),end)
                    raise ValueError('work_first')
            self.assertEqual(caught.exception.driver_cleanup_errors,[dict(
                phase='provider_revoke',type='OSError',reason='driver_provider_revoke_unconfirmed')])

    def test_stale_bind_and_revoke_before_http_commit(self):
        for mode in ('closed','generation','peer_changed','ticket','disconnect','healthy'):
            station=Station('healthy')
            with patch('workbench.local_run_provider._installed_station',return_value=station):
                plan=prepare_run_channel(self.profile)
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp, \
                    DeviceLease('synthetic',tmp) as lease, socket.socket() as listener:
                listener.bind(('127.0.0.1',0));listener.listen();listener.settimeout(2)
                addr=listener.getsockname()
                endpoint=SimpleNamespace(address=addr,generation=ServiceGeneration())
                end=time.monotonic()+3
                c=Coordinator(plan,lease,end)
                c.request('reserve',dict(resource=lease.key,lease=lease.verification_key))
                c.request('ready',{})
                with socket.create_connection(addr) as held,listener.accept()[0] as remote:
                    def verify_peer(limit):
                        if mode=='peer_changed':raise ValueError('changed')
                    c.attach(endpoint,held,7,verify_peer)
                    scope=dict(transport=7,local=list(held.getsockname()),peer=list(addr))
                    if mode in ('closed','generation','peer_changed'):
                        if mode=='closed':
                            remote.shutdown(socket.SHUT_WR)
                            self.assertEqual(held.recv(1,socket.MSG_PEEK),b'')
                        elif mode=='generation':endpoint.generation.revoke()
                        with self.assertRaises(ValueError):c.request('bind',scope)
                        self.assertNotIn('bind',station.events)
                        continue
                    c.request('bind',scope)
                    def checked(limit):
                        c.current()
                        if mode=='ticket':station.revoke()
                        if mode=='disconnect':
                            remote.shutdown(socket.SHUT_WR)
                            self.assertEqual(held.recv(1,socket.MSG_PEEK),b'')
                        return limit
                    checked.commit=c.commit
                    http=DeadlineHTTP('http://127.0.0.1:'+str(addr[1]),Mock(),2,2)
                    http.resource_guard=checked
                    try:
                        # Queue a complete response on the test socket before recv.
                        import threading
                        frames=[]
                        def reply():
                            with listener.accept()[0] as peer:
                                peer.settimeout(2)
                                data=peer.recv(4096)
                                frames.append(data)
                                if data:peer.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}')
                        worker=threading.Thread(target=reply)
                        worker.start()
                        if mode=='healthy':self.assertEqual(http.request('GET','/status'),{})
                        else:
                            with self.assertRaisesRegex(Halt,'binding_unverified'):http.request('GET','/status')
                            self.assertFalse(http.may_have_sent)
                        worker.join(3)
                        self.assertEqual([bool(f) for f in frames],[mode=='healthy'])
                    finally:http.close()

    def test_denied_release_is_not_a_successful_close(self):
        station=Station('denied')
        with patch('workbench.local_run_provider._installed_station',return_value=station):
            plan=prepare_run_channel(self.profile)
        with tempfile.TemporaryDirectory() as tmp, DeviceLease('synthetic',tmp) as lease:
            end=time.monotonic()+3
            with serve_run(plan,lease,end) as client:
                client.exchange('reserve',dict(resource=lease.key,lease=lease.verification_key),end)
                with self.assertRaisesRegex(ValueError,'release_denied'):
                    client.exchange('release',{},end)
        self.assertEqual(station.events,['reserve','release','revoked'])

    def test_wrapped_ticket_release_preserves_denial_and_unknown(self):
        from workbench.station_runtime import OwnedTicket
        for reply,status in ((True,'confirmed'),(False,'denied'),(None,'unconfirmed'),
                             (TimeoutError(),'unconfirmed')):
            with self.subTest(status=status,reply=reply),tempfile.TemporaryDirectory() as tmp, \
                    DeviceLease('synthetic',tmp) as lease:
                station=Station('healthy')
                station.release=Mock(side_effect=[reply])
                station.reserve=Mock(return_value=OwnedTicket(station,lease.verification_key))
                with patch('workbench.local_run_provider._installed_station',return_value=station):
                    plan=prepare_run_channel(self.profile)
                end=time.monotonic()+3
                with self.assertRaisesRegex(ValueError,'work_first') as caught:
                    with serve_run(plan,lease,end) as client:
                        with client.phase('reserve',dict(resource=lease.key,lease=lease.verification_key),
                                          'release',end):
                            raise ValueError('work_first')
                self.assertEqual(caught.exception.driver_provider_release['status'],status)
                station.release.assert_called_once()

    def test_settlement_checks_generation_without_holding_it_across_io(self):
        from workbench.station_runtime import OwnedTicket
        from concurrent.futures import ThreadPoolExecutor
        for op in ('unbind','release'):
            for case in ('healthy','changed','revoked','lost','late'):
                with self.subTest(op=op,case=case),ThreadPoolExecutor(1) as pool:
                    original=ServiceGeneration()
                    raw=Mock(generation=original)
                    ticket=OwnedTicket(raw,'key')
                    if op=='unbind':ticket.phase='bound'
                    def complete(end):
                        if case=='changed':raw.generation=ServiceGeneration()
                        if case=='revoked':pool.submit(original.revoke).result(timeout=1)
                        if case=='lost':raise TimeoutError()
                        if case=='late':clock.return_value=end
                        return True
                    getattr(raw,op).side_effect=complete
                    with patch('time.monotonic',return_value=100) as clock:
                        if case=='healthy':
                            self.assertTrue(getattr(ticket,op)(102))
                            self.assertEqual(ticket.phase,'closed' if op=='release' else 'unbound')
                        else:
                            with self.assertRaises((ValueError,TimeoutError)):
                                getattr(ticket,op)(102)
                            self.assertEqual(ticket.phase,'unconfirmed')
                            self.assertEqual(ticket.cleanup_failure['phase'],'provider_'+op)
                        with self.assertRaises(ValueError):
                            getattr(ticket,op)(103)
                    getattr(raw,op).assert_called_once()

    def test_cleanup_stale_before_dispatch(self):
        from workbench.station_runtime import OwnedTicket
        for op in ('unbind','release'):
            for case in ('changed','revoked'):
                with self.subTest(op=op,case=case):
                    original=ServiceGeneration()
                    raw=Mock(generation=original)
                    ticket=OwnedTicket(raw,'key')
                    if op=='unbind':ticket.phase='bound'
                    if case=='changed':raw.generation=ServiceGeneration()
                    else:original.revoke()
                    with self.assertRaises(ValueError):
                        getattr(ticket,op)(time.monotonic()+1)
                    self.assertEqual(ticket.phase,'unconfirmed')
                    self.assertEqual(ticket.cleanup_failure['phase'],'provider_'+op)
                    getattr(raw,op).assert_not_called()

    def test_release_change_preserves_primary_and_cleanup(self):
        from workbench.station_runtime import OwnedTicket
        with tempfile.TemporaryDirectory() as tmp,DeviceLease('synthetic',tmp) as lease:
            station=Station('healthy')
            owner=OwnedTicket(station,lease.verification_key)
            station.reserve=Mock(return_value=owner)
            def changed(end):
                station.generation=ServiceGeneration()
                return True
            station.release=Mock(side_effect=changed)
            with patch('workbench.local_run_provider._installed_station',return_value=station):
                plan=prepare_run_channel(self.profile)
            end=time.monotonic()+3
            with self.assertRaisesRegex(ValueError,'work_first') as caught:
                with serve_run(plan,lease,end) as client:
                    with client.phase('reserve',dict(resource=lease.key,lease=lease.verification_key),
                                      'release',end):
                        raise ValueError('work_first')
            self.assertEqual(caught.exception.driver_provider_release['status'],'unconfirmed')
            self.assertEqual([e['phase'] for e in caught.exception.driver_cleanup_errors],
                             ['provider_release','provider_revoke'])
            station.release.assert_called_once()
            self.assertEqual(station.events,[])
            station.generation.check_live()

    def test_lease_and_order_errors_close_the_private_peer(self):
        for case in ('eof','other_lease','early_terminal','lost_grant','wrong_order'):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp, \
                    DeviceLease('synthetic',tmp) as lease:
                station=Station('healthy')
                with patch('workbench.local_run_provider._installed_station',return_value=station):
                    plan=prepare_run_channel(self.profile)
                end=time.monotonic()+3
                with serve_run(plan,lease,end) as client:
                    self.assertFalse(client.sock.get_inheritable())
                    self.assertFalse(client.sock.getsockname())
                    claim=dict(resource=lease.key,lease=lease.verification_key)
                    if case=='other_lease':
                        with self.assertRaisesRegex(ValueError,'provider_closed'):
                            client.exchange('reserve',dict(claim,lease='wrong'),end)
                    else:
                        client.exchange('reserve',claim,end)
                        if case=='lost_grant':station.grant='expired'
                        if case!='eof':
                            with self.assertRaisesRegex(ValueError,'provider_closed'):
                                client.exchange({'lost_grant':'ready','wrong_order':'bind',
                                                 'early_terminal':'terminal'}[case],{},end)
                self.assertEqual(station.events,[] if case=='other_lease' else ['reserve','revoked'])
                with self.assertRaisesRegex(ValueError,'coordinator_binding'):
                    with serve_run(plan,lease,end):self.fail('reused local plan')
