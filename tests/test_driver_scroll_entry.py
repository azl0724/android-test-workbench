import copy
import unittest
from unittest.mock import Mock, patch
import test_driver_entry as entry
from workbench.driver_entry import ScopedLegacyDevice, load_scope


class ScrollEntryTests(unittest.TestCase):
    setUp=entry.EntryTests.setUp
    write=entry.EntryTests.write

    def prepare(self):
        self.profile['scroll_grants']=[dict(package=self.package,authorization_ref='fixture-grant',
            page_anchor=['content-desc','page:C'],container=['content-desc','container:catalog'],
            same_page=True,directions=['down'])]
        self.profile['allowed_operations'].append('scroll')
        self.write()

    def test_grants_bind_authorization_package_container_and_operation(self):
        self.prepare();original=copy.deepcopy(self.profile)
        for field,value in [('authorization_ref','other'),('package','other.app'),('same_page',False),
                            ('directions',['left']),('container',['text','catalog'])]:
            with self.subTest(field=field):
                self.profile=copy.deepcopy(original);self.profile['scroll_grants'][0][field]=value;self.write()
                with self.assertRaises(ValueError):load_scope(self.package,self.p,self.t)
        self.profile=copy.deepcopy(original);self.profile['scroll_grants']*=2;self.write()
        with self.assertRaisesRegex(ValueError,'duplicate'):load_scope(self.package,self.p,self.t)
        self.profile=copy.deepcopy(original);self.profile['allowed_operations'].remove('scroll');self.write()
        with self.assertRaisesRegex(ValueError,'lifecycle_scope'):load_scope(self.package,self.p,self.t)

    def test_preflight_and_runtime_direction_scope(self):
        self.prepare();device=ScopedLegacyDevice(self.package,self.p,self.t,self.root/'ledger')
        device.validate_rules([{'steps':[{'scroll':'down'}]}])
        with self.assertRaisesRegex(ValueError,'scroll_unverified'):
            device.validate_rules([{'steps':[{'scroll':'up'}]}])
        device.observer=Mock();device.observer.nodes=[]
        with patch('workbench.driver_entry.ScopedScroller.step') as step:
            with self.assertRaisesRegex(ValueError,'ambiguous'):device.scroll('down')
            step.assert_not_called()
        self.assertFalse((self.root/'ledger').exists())

    def test_matching_container_invokes_shared_scoped_gesture(self):
        self.prepare();device=ScopedLegacyDevice(self.package,self.p,self.t,self.root/'ledger')
        device.observer=Mock(package=self.package)
        device.session='/session/synthetic'
        device.observer.nodes=[('anchor',{'content-desc':'page:C'}),('container',{'content-desc':'container:catalog'})]
        result=dict(can_scroll_more=False,moved=False,command='http-gesture',
                    before={'identity':{'viewport_signature':'view'}},
                    after={'identity':{'viewport_signature':'view','logical_page':'page'}})
        with patch('workbench.driver_entry.ScopedScroller.step',return_value=result) as step:
            self.assertFalse(device.scroll('down'));step.assert_called_once_with('down')
        receipt=device.scroll_receipt('down')
        self.assertEqual(receipt['dispatch_id'],'http-gesture');self.assertFalse(receipt['moved'])
        with self.assertRaisesRegex(ValueError,'receipt_missing'):device.scroll_receipt('down')
        device.observer.nodes.append(('duplicate',{'content-desc':'container:catalog'}))
        with patch('workbench.driver_entry.ScopedScroller.step') as step:
            with self.assertRaisesRegex(ValueError,'ambiguous'):device.scroll('down')
            step.assert_not_called()
