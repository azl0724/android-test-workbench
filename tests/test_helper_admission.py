import copy
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from workbench.helper_admission import PACKAGES, validate_helper_identities, validate_bound_observation
from workbench.driver_session import owned_session


class HelperAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.expected={p:dict(version_code=7,signer_sha256='a'*64,authorization_ref='synthetic-grant') for p in PACKAGES}

    def test_trusted_host_contract_matches_both_components(self):
        self.assertTrue(validate_helper_identities(self.expected,copy.deepcopy(self.expected),'synthetic-grant'))

    def test_bound_observation_rejects_stale_cross_device_lease_and_attempt(self):
        context=dict(device_key='synthetic-device-key',lease_key='lease-one',attempt_key='attempt-one',
                     authorization_ref='synthetic-grant',now=20)
        envelope=dict(device_key=context['device_key'],lease_key=context['lease_key'],
                      attempt_key=context['attempt_key'],observed_at=10,expires_at=30,
                      components=copy.deepcopy(self.expected))
        self.assertTrue(validate_bound_observation(self.expected,envelope,**context))
        for field in ('device_key','lease_key','attempt_key','observed_at','expires_at','components'):
            damaged=copy.deepcopy(envelope)
            damaged[field]=({'device_key':'other','lease_key':'other','attempt_key':'other',
                             'observed_at':21,'expires_at':20,'components':{}})[field]
            with self.subTest(field=field),self.assertRaises(ValueError):
                validate_bound_observation(self.expected,damaged,**context)
        for now in (float('nan'),float('inf'),True,30,9):
            with self.assertRaises(ValueError):
                validate_bound_observation(self.expected,envelope,**dict(context,now=now))

    def test_missing_mismatched_unknown_and_fake_success_fail(self):
        for component in PACKAGES:
            for fault in ('missing','version','signature','owner','name_only','success_only'):
                observed=copy.deepcopy(self.expected)
                if fault=='missing':observed.pop(component)
                elif fault=='version':observed[component]['version_code']=8
                elif fault=='signature':observed[component]['signer_sha256']='b'*64
                elif fault=='owner':observed[component]['authorization_ref']='unknown'
                elif fault=='name_only':observed[component]={}
                else:observed[component]={'success':True}
                with self.subTest(component=component,fault=fault),self.assertRaises(ValueError):
                    validate_helper_identities(self.expected,observed,'synthetic-grant')

    def test_production_gate_never_trusts_static_claims_or_starts_io(self):
        profile=dict(serial='synthetic',package='fixture.app',activity='.Main',system_port=8297,
                     runtime={k:'/synthetic' for k in ('runtime','candidate','sdk','node','java')})
        for claims in (None,list(PACKAGES),self.expected,{'success':True}):
            profile['helper_packages']=claims
            with patch('workbench.driver_session.verify_code'),patch('workbench.driver_session.verify_toolchain'), \
                 patch('workbench.driver_session.DeviceLease') as lease, \
                 patch('workbench.driver_session.ManagedAppium') as server, \
                 patch('workbench.driver_session.DeadlineHTTP') as http, \
                 patch('subprocess.Popen') as process,patch('subprocess.run') as run:
                with self.assertRaisesRegex(ValueError,'helper_live_verifier_unavailable'):
                    with owned_session(profile,dict(max_seconds=1,max_actions=1),Path('/synthetic'),Mock()):pass
                for action in (lease,server,http,process,run):action.assert_not_called()
