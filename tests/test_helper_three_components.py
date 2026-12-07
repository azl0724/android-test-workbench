"""G0 host contract only: no installed identity or real provider is asserted."""
import copy
import json
import unittest
from unittest.mock import patch

import test_driver_entry
from workbench.cli import execute
from workbench.driver_entry import load_scope
from workbench.helper_admission import PACKAGES, validate_helper_identities


REQUIRED = ('io.appium.uiautomator2.server',
            'io.appium.uiautomator2.server.test', 'io.appium.settings')


class ThreeComponentTests(unittest.TestCase):
    setUp = test_driver_entry.EntryTests.setUp
    write = test_driver_entry.EntryTests.write
    args = test_driver_entry.EntryTests.args

    def identities(self):
        return {p: dict(version_code=i+1, signer_sha256=str(i+1)*64,
                        authorization_ref='synthetic-grant')
                for i, p in enumerate(REQUIRED)}

    def test_exact_three_component_contract_and_distinct_signers(self):
        self.assertEqual(PACKAGES, REQUIRED)
        expected = self.identities()
        self.assertTrue(validate_helper_identities(expected, copy.deepcopy(expected), 'synthetic-grant'))

    def test_two_component_legacy_manifest_is_incomplete(self):
        expected = self.identities()
        expected.pop('io.appium.settings')
        with self.assertRaisesRegex(ValueError, 'helper_missing_or_extra'):
            validate_helper_identities(expected, expected, 'synthetic-grant')

    def test_pinned_androidtest_zero_is_a_build_identity_not_a_default(self):
        expected=self.identities()
        test=REQUIRED[1]
        expected[test].update(version_code=0,
            signer_sha256='a40da80a59d170caa950cf15c18c454d47a39b26989d8b640ecd745ba71bf5dc',
            installed_apk_sha256s=['f18ce4e6fc9ca7606875bca4f9739b2e1d3f0bf3544c432e071ff2d24f43ed31'])
        validate_helper_identities(expected,copy.deepcopy(expected),'synthetic-grant')
        for key,value in [('version_code',False),('version_code',None),('version_code',-1),
                          ('installed_apk_sha256s',[]),('installed_apk_sha256s',['0'*64]),
                          ('installed_apk_sha256s',expected[test]['installed_apk_sha256s']+['1'*64]),
                          ('signer_sha256','f'*64),('authorization_ref','other')]:
            wrong=copy.deepcopy(expected);wrong[test][key]=value
            for authority in (expected,wrong):
                with self.subTest(key=key,value=value),self.assertRaises(ValueError):
                    validate_helper_identities(authority,wrong,'synthetic-grant')
        for package in (REQUIRED[0],REQUIRED[2]):
            wrong=copy.deepcopy(expected);wrong[package]=wrong[test]
            with self.assertRaises(ValueError):
                validate_helper_identities(wrong,wrong,'synthetic-grant')
        del expected[test]['installed_apk_sha256s']
        with self.assertRaises(ValueError):
            validate_helper_identities(expected,expected,'synthetic-grant')

    def test_each_component_identity_and_owner_are_independent(self):
        expected = self.identities()
        for package in REQUIRED:
            for field, value in [('version_code', 99), ('signer_sha256', 'f'*64),
                                 ('authorization_ref', 'other'), ('version_code', None)]:
                observed = copy.deepcopy(expected)
                observed[package][field] = value
                with self.subTest(package=package, field=field), self.assertRaises(ValueError):
                    validate_helper_identities(expected, observed, 'synthetic-grant')

    def test_scope_requires_all_three_before_session(self):
        self.profile['helper_packages'] = list(REQUIRED)
        self.write()
        profile, _ = load_scope(self.package, self.p, self.t)
        self.assertEqual(profile['helper_packages'], list(REQUIRED))
        for packages in [list(REQUIRED[:2]), list(REQUIRED)+[REQUIRED[2]], list(REQUIRED[1:])]:
            self.profile['helper_packages'] = packages
            self.write()
            with patch('workbench.driver_entry.owned_session') as session:
                code, folder = execute(self.args())
            self.assertEqual(code, 2)
            self.assertIn('driver_lifecycle_scope', json.loads((folder/'report.json').read_text())['errors'])
            session.assert_not_called()

    def test_real_cli_three_component_profile_stops_at_production_gate(self):
        self.profile['helper_packages'] = list(REQUIRED)
        self.write()
        # Only host code/toolchain checks are substituted. The production helper
        # gate, ScopedLegacyDevice and report path remain real.
        with patch('workbench.driver_session.verify_code'), patch('workbench.driver_session.verify_toolchain'), \
             patch('workbench.driver_session.DeviceLease') as lease, \
             patch('workbench.driver_session.ManagedAppium') as server, \
             patch('workbench.driver_session.DeadlineHTTP') as http, \
             patch('subprocess.Popen') as process, patch('subprocess.run') as command:
            code, folder = execute(self.args())
        self.assertEqual(code, 2)
        report = json.loads((folder/'report.json').read_text())
        self.assertTrue(any('helper_live_verifier_unavailable' in e for e in report['errors']), report)
        for operation in (lease, server, http, process, command):
            operation.assert_not_called()

    def test_static_and_historical_claims_never_authorize_production(self):
        from workbench.helper_admission import verify_preinstalled_helpers
        for kind in ('host_static_artifact_only', 'historical_emulator', 'live', None):
            claim = dict(helper_packages=list(REQUIRED), evidence_kind=kind,
                         components=self.identities(), authenticated=True)
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, 'helper_live_verifier_unavailable'):
                verify_preinstalled_helpers(claim)
