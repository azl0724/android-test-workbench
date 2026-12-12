import unittest
from unittest.mock import Mock, patch
from workbench.driver_entry import ScopedLegacyDevice
from workbench.rules import run_rules


class ActionReceiptTests(unittest.TestCase):
    def observation_device(self):
        device=object.__new__(ScopedLegacyDevice)
        device.package='fixture.app';device.session='/session/synthetic';device.observer=Mock()
        device.observer.nodes=[('node',{'content-desc':'Home','text':'secret text','package':'fixture.app'})]
        device.observer.last_links=dict(before='http-1',inventory='http-2',after='http-3')
        device.observer.snapshot.return_value=dict(allowed=True,page='H',viewport=0)
        return device

    def test_assertion_receipt_matches_consumed_source_and_omits_text(self):
        device=self.observation_device();device.source()
        receipt=device.assertion_receipt('expect',{'desc':'Home'})
        self.assertEqual(receipt['match_count'],1)
        self.assertEqual(receipt['links']['inventory'],'http-2')
        self.assertNotIn('secret text',str(receipt));self.assertNotIn('Home',str(receipt))
        with self.assertRaisesRegex(ValueError,'missing'):device.assertion_receipt('expect',{'desc':'Home'})
        device.source()
        with self.assertRaisesRegex(ValueError,'mismatch'):device.assertion_receipt('expect_absent',{'desc':'Home'})
        with self.assertRaisesRegex(ValueError,'missing'):device.assertion_receipt('expect',{'desc':'Home'})
        device.source();receipt=device.assertion_receipt('expect_absent',{'desc':'Absent'})
        self.assertEqual(receipt['match_count'],0)

    def test_failed_source_and_missing_links_never_reuse_old_observation(self):
        device=self.observation_device();device.source()
        device.observer.snapshot.side_effect=ValueError('foreign')
        with self.assertRaises(ValueError):device.source()
        with self.assertRaisesRegex(ValueError,'missing'):device.assertion_receipt('expect',{'desc':'Home'})
        device.observer.snapshot.side_effect=None;device.observer.last_links={};device.source()
        with self.assertRaisesRegex(ValueError,'links_missing'):device.assertion_receipt('expect',{'desc':'Home'})

    def test_tap_returns_only_matching_completed_command(self):
        device=self.observation_device();device.profile={'navigation':[['content-desc','Home']]}
        device.adapter=Mock(last_completed_dispatch='semantic-4',last_completed_command='http-8')
        with patch('workbench.driver_entry.descriptors',return_value=[{'id':'button','item':'row'}]):
            result=device.tap({'desc':'Home'})
            self.assertEqual(result['dispatch_id'],'http-8')
            self.assertEqual(device.adapter.request.call_args.kwargs['category'],'user_action')
            device.adapter.last_completed_command=None
            with self.assertRaisesRegex(ValueError,'receipt_missing'):device.tap({'desc':'Home'})

    def test_optional_but_declared_assertion_hook_requires_receipt(self):
        class Device:
            def restart(self):pass
            def source(self):return '<hierarchy><node package="fixture.app" text="Home"/></hierarchy>'
            def assertion_receipt(self,*args):return None
        rule=dict(id='home',name='Home',timeout=0,steps=[{'expect':{'text':'Home'}}])
        attempt=run_rules(Device(),'fixture.app',[rule])['coverage'][0]['attempts'][0]
        self.assertEqual(attempt['status'],'blocked');self.assertNotIn('assertions',attempt)

    def test_back_user_action_and_recovery_are_distinct(self):
        device=object.__new__(ScopedLegacyDevice)
        device.package='fixture.app';device.session='/session/synthetic';device.adapter=Mock()
        device.adapter.last_completed_dispatch='semantic-3';device.adapter.last_completed_command='http-7'
        receipt=device.rule_back()
        device.adapter.request.assert_called_once_with('back',category='user_action')
        self.assertEqual(receipt['dispatch_id'],'http-7')
        device.adapter.request.reset_mock();device.back()
        device.adapter.request.assert_called_once_with('back',category='recovery')
        device.adapter.last_completed_command=None
        with self.assertRaisesRegex(ValueError,'receipt_missing'):device.rule_back()

    def test_rule_records_only_returned_completed_receipts(self):
        class Device:
            def restart(self):pass
            def scroll(self,direction):pass
            def scroll_receipt(self,direction):return {'dispatch_id':'http-2','moved':False}
            def rule_back(self):return {'dispatch_id':'http-3'}
            def source(self):return '<hierarchy><node package="fixture.app" text="Home"/></hierarchy>'
        rule=dict(id='nav',name='Navigation',steps=[{'scroll':'down'},{'back':True},{'expect':{'text':'Home'}}])
        result=run_rules(Device(),'fixture.app',[rule]);attempt=result['coverage'][0]['attempts'][0]
        self.assertEqual(attempt['status'],'passed')
        self.assertEqual(attempt['actions'],[{'step':1,'receipt':{'dispatch_id':'http-2','moved':False}}])
        self.assertEqual(attempt['navigation_actions'],[{'step':2,'receipt':{'dispatch_id':'http-3'}}])
        class Bad(Device):
            def rule_back(self):return None
        failed=run_rules(Bad(),'fixture.app',[rule])['coverage'][0]['attempts'][0]
        self.assertEqual(failed['status'],'blocked');self.assertNotIn('navigation_actions',failed)
