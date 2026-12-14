import unittest
from workbench.ui_elements import FIELDS
from workbench.driver_errors import Halt
from workbench.ui_viewport import viewport_identity

PACKAGE = 'dev.workbench.fixture.scroll'

def node(desc, **kwargs):
    n = dict.fromkeys(FIELDS, '')
    n.update(package=PACKAGE, **{'content-desc':desc}, displayed='true', enabled='true',
             clickable='false', scrollable='false')
    n.update(kwargs)
    return n

class ViewportIdentityTests(unittest.TestCase):
    def nodes(self, item='item:0'):
        return [('a',node('page:C')), ('c',node('container:catalog',scrollable='true')),
                ('r',node(item,clickable='true',**{'resource-id':'android:id/button1'}))]

    def classify(self, nodes):
        return viewport_identity(nodes,PACKAGE,('content-desc','page:C'),('content-desc','container:catalog'))

    def test_visible_items_change_viewport_not_declared_page(self):
        a,b=self.classify(self.nodes()),self.classify(self.nodes('item:23'))
        self.assertEqual(a['logical_page'],b['logical_page'])
        self.assertNotEqual(a['viewport_signature'],b['viewport_signature'])
        self.assertNotEqual(a['controls'][-1]['item'],b['controls'][-1]['item'])
        self.assertFalse(a['same_page_scroll']);self.assertFalse(a['ancestry_verified'])

    def test_runtime_references_do_not_change_identity(self):
        a=self.classify(self.nodes());b=self.classify([(ref+'new',n) for ref,n in self.nodes()])
        self.assertEqual(a['logical_page'],b['logical_page'])
        self.assertEqual(a['viewport_signature'],b['viewport_signature'])
        self.assertNotEqual(a['container_element_hash'],b['container_element_hash'])

    def test_anchor_state_changes_page_identity(self):
        nodes=self.nodes();a=self.classify(nodes);nodes[0][1]['selected']='true'
        self.assertNotEqual(a['logical_page'],self.classify(nodes)['logical_page'])

    def test_missing_duplicate_foreign_and_disabled_fail_closed(self):
        cases=[self.nodes()[1:],self.nodes()+[('duplicate',node('page:C'))]]
        for field,value in [('package','foreign.app'),('scrollable','false'),('enabled','false')]:
            nodes=self.nodes();nodes[1][1][field]=value;cases.append(nodes)
        for nodes in cases:
            with self.subTest(nodes=nodes),self.assertRaises(Halt):self.classify(nodes)

    def test_same_anchor_container_and_bad_selectors(self):
        for anchor in [('content-desc','container:catalog'),('class','x'),('',None)]:
            with self.subTest(anchor=anchor),self.assertRaises(Halt):
                viewport_identity(self.nodes(),PACKAGE,anchor,('content-desc','container:catalog'))
