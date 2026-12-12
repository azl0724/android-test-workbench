import copy
import unittest
from workbench.ui_scroll import ScopedScroller
from workbench.ui_elements import fingerprint
from workbench.ui_http_evidence import command_evidence,response_evidence
from workbench.driver_errors import Halt

class Observer:
    package='fixture.app';session='/session/private'
    def __init__(self):
        self.http=self;self.nodes=[('container',{})];self.calls=[];self.count=0
        self.journal=self;self.events=[]
        self.after='second';self.page='page';self.more=True;self.expired=False;self.foreign=False
    def check_business(self):
        if self.expired:raise Halt('time_limit')
    def inspect_viewport(self,*args):
        self.count+=1
        return {'identity':{'logical_page':'page' if self.count==1 else self.page,
            'viewport_signature':'first' if self.count==1 else self.after,
            'container_element_hash':fingerprint('container'),'ancestry_verified':True}}
    def guard(self):
        if self.foreign:raise Halt('window_out_of_scope')
    def request(self,*args,**kwargs):
        self.check_business();self.calls.append((args,kwargs));self.last_completed_dispatch='http-gesture'
        return {'value':self.more}
    def append(self,kind,**data):self.events.append((kind,data))

def grant():
    return dict(package='fixture.app',authorization_ref='fixture-grant',same_page=True,
                page_anchor=['content-desc','page:C'],container=['content-desc','catalog'],directions=['down','up'])

class ScrollTests(unittest.TestCase):
    def test_restore_rechecks_page_before_gesture(self):
        o=Observer()
        with self.assertRaisesRegex(Halt,'page_mismatch'):
            ScopedScroller(o,grant()).step('up',category='recovery',expected_page='different')
        self.assertEqual(o.calls,[])
    def test_actual_container_command_and_boolean_end_marker(self):
        o=Observer();o.more=False
        result=ScopedScroller(o,grant()).step('down')
        self.assertTrue(result['moved']);self.assertFalse(result['can_scroll_more'])
        self.assertEqual(result['command'],'http-gesture')
        self.assertEqual(o.events[0][0],'scroll_result')
        self.assertEqual(o.events[0][1]['step'],result)
        args,kw=o.calls[0];self.assertEqual(kw,{'category':'user_action'})
        command=command_evidence(*args)
        self.assertEqual(command['kind'],'container_scroll')
        self.assertEqual(command['element_hash'],fingerprint('container'))
        self.assertEqual(response_evidence(command,{'value':False}),{'acknowledged':True,'can_scroll_more':False})
        self.assertEqual(response_evidence(command,{'value':0}),{})

    def test_missing_grant_scope_direction_and_deadline_zero_gestures(self):
        for change in ({'same_page':False},{'authorization_ref':''},{'package':'other.app'},
                       {'container':['text','any']},{'directions':['left']}):
            o=Observer();g=grant();g.update(change)
            with self.assertRaises(Halt):ScopedScroller(o,g)
            self.assertEqual(o.calls,[])
        for mode in ('deadline','foreign','direction'):
            o=Observer();o.expired=mode=='deadline';o.foreign=mode=='foreign'
            with self.assertRaises(Halt):ScopedScroller(o,grant()).step('left' if mode=='direction' else 'down')
            self.assertEqual(o.calls,[])

    def test_mismatch_no_progress_and_bad_receipt_do_not_retry(self):
        for mode in ('page','no_progress','bad_receipt'):
            o=Observer()
            if mode=='page':o.page='different'
            if mode=='no_progress':o.after='first'
            if mode=='bad_receipt':o.more=None
            with self.assertRaises(Halt):ScopedScroller(o,grant()).step('down')
            self.assertEqual(len(o.calls),1)

    def test_grant_copy_and_already_at_end(self):
        o=Observer();o.after='first';o.more=False;g=grant();scroller=ScopedScroller(o,g)
        g['directions'].clear();g['container'][1]='changed'
        result=scroller.step('up',category='recovery')
        self.assertFalse(result['moved']);self.assertFalse(result['can_scroll_more'])
        self.assertEqual(scroller.grant['container'][1],'catalog')
