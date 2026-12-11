import tempfile
import time
import unittest
from unittest.mock import patch

from local_station_fixture import Station
from workbench.device_lease import DeviceLease
from workbench.helper_admission import prepare_run_channel
from workbench.local_run_provider import serve_run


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
