import unittest
from unittest.mock import Mock
from workbench.driver_entry import ScopedLegacyDevice
from workbench.rules import run_rules


class ActionReceiptTests(unittest.TestCase):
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
