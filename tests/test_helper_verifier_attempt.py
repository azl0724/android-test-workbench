import copy
import unittest
from unittest.mock import Mock
from workbench.helper_admission import PACKAGES,HelperVerificationAttempt


class VerifierAttemptTests(unittest.TestCase):
    def setUp(self):
        self.expected={p:dict(version_code=1,signer_sha256='a'*64,authorization_ref='grant') for p in PACKAGES}
        self.context=dict(device_key='device-one',lease_key='lease-one',attempt_key='attempt-one')
        self.observation=dict(self.context,observed_at=10,expires_at=20,components=copy.deepcopy(self.expected))
        self.provider=Mock(return_value=self.observation)
        self.active=Mock(return_value=dict(self.context))

    def instance(self):
        return HelperVerificationAttempt(self.expected,**self.context,authorization_ref='grant',
            provider=self.provider,active_context=self.active,clock=lambda:15)

    def test_positive_single_use_does_not_requery(self):
        attempt=self.instance();self.assertTrue(attempt.consume())
        with self.assertRaisesRegex(ValueError,'consumed'):attempt.consume()
        self.provider.assert_called_once_with(self.context)

    def test_failed_or_stale_attempt_is_also_consumed(self):
        for bad in ('missing','expiry','signature','version','owner','device'):
            self.setUp()
            if bad=='missing':self.observation['components'].pop(PACKAGES[0])
            elif bad=='expiry':self.observation['expires_at']=14
            elif bad=='device':self.observation['device_key']='other'
            else:
                field={'signature':'signer_sha256','version':'version_code','owner':'authorization_ref'}[bad]
                self.observation['components'][PACKAGES[0]][field]={'signature':'b'*64,'version':2,'owner':'other'}[bad]
            attempt=self.instance()
            with self.assertRaises(ValueError):attempt.consume()
            with self.assertRaisesRegex(ValueError,'consumed'):attempt.consume()
            self.provider.assert_called_once()

    def test_inactive_lease_does_not_query_and_changed_lease_invalidates(self):
        self.active.return_value=None
        with self.assertRaisesRegex(ValueError,'not_active'):self.instance().consume()
        self.provider.assert_not_called()
        self.active.side_effect=[self.context,dict(self.context,lease_key='new')]
        with self.assertRaisesRegex(ValueError,'changed'):self.instance().consume()

    def test_manifest_snapshot_and_provider_required(self):
        attempt=self.instance();self.expected[PACKAGES[0]]['version_code']=2
        self.assertTrue(attempt.consume())
        self.provider=None
        with self.assertRaisesRegex(ValueError,'provider_required'):self.instance()
