"""No SDK or device: exercise the exact output reducer and session command set."""
from contextlib import ExitStack
import json
import shutil
import socket
import subprocess
import threading
import time
import tempfile
from pathlib import Path
import unittest
from types import SimpleNamespace

from workbench.peer_observation import Observations, TARGET, _FOCUS_FILTER, _SETTINGS, _FIND


class ObservationTests(unittest.TestCase):
    def test_last_two_sealed_connections_are_for_cleanup(self):
        from workbench.sealed_listener import SealedListener
        pool=SealedListener()
        with socket.socket(socket.AF_UNIX) as listener,socket.socket() as ordinary,socket.socket() as reserved:
            pool.listener=listener
            terminal=object()
            pool.clients=[ordinary,reserved,terminal]
            self.assertIs(pool.take(),ordinary)
            with self.assertRaisesRegex(ValueError,'pool_exhausted'):pool.take()
            self.assertIs(pool.take(cleanup=True),reserved)
            self.assertIs(pool.take(cleanup=True),terminal)
            with self.assertRaisesRegex(ValueError,'pool_exhausted'):pool.take(cleanup=True)

    @unittest.skipUnless(Path('/usr/bin/openssl').is_file(),'host verifier')
    def test_navigation_restricts_signed_intent_and_inventory(self):
        from test_station_deployment import enroll, Station
        from workbench.local_run_provider import prepare
        from workbench.device_lease import DeviceLease
        with ExitStack() as stack:
            root=Path(stack.enter_context(tempfile.TemporaryDirectory()))
            station=Station('healthy')
            host=enroll(stack,root,station)
            host.account.return_value=root/'leases'
            profile=dict(serial='synthetic',package=TARGET,authorization_ref=station.grant,
                         schema='android-ui-device/1',data_scope='read_only',_task_digest='b'*64,
                         _invocation={'command':'retest'},allowed_operations=['observe','navigate','back'],
                         home_anchor=['content-desc','Home'],navigation=[['content-desc','Open']])
            plan=prepare(profile)
            profile['navigation'][0][1]='Other'
            lease=stack.enter_context(DeviceLease('synthetic',root/'leases'))
            self.assertIs(plan.station.reserve(lease,time.monotonic()+5),station)
            self.assertEqual(host.activated,['retest'])
            owner=SimpleNamespace(state='started',plan=plan)
            session='/session/outer'
            bridge=SimpleNamespace(phase='opened',outer_session=session,thread=threading.get_ident(),owner=owner)
            r=Observations(bridge,None)
            home={'content-desc':'Home','enabled':True,'clickable':False}
            link={'content-desc':'Open','clickable':True,'enabled':True,'checkable':False}
            r.inventory=[('h',home),('link',link)]
            r.configured=r.focused=True
            r.until=time.monotonic()+2
            def action(path='/element/link/click',category='user_action'):
                return r.prepare('POST',session+path,b'{}',category)
            self.assertEqual(action(),'tap:link')
            for path in ('/back','/element/h/click','/element/missing/click','/element/../click'):
                with self.assertRaises(ValueError):action(path)
            with self.assertRaises(ValueError):action(category='observation')
            with self.assertRaises(ValueError):action(category='recovery')
            for key,value in [('content-desc','Other'),('clickable',False),('enabled',False),
                              ('checkable',True),('checkable',None),('checkable',0),('checkable','')]:
                r.inventory=[('h',home),('link',{**link,key:value})]
                with self.assertRaises(ValueError):action()
            r.inventory=[('h',home),('link',link),('twin',link)]
            with self.assertRaises(ValueError):action()
            r.inventory=[('h',home),('link',{k:v for k,v in link.items() if k!='checkable'})]
            with self.assertRaises(ValueError):action()
            r.inventory=[('h',home),('link',link),('twin',link)]
            r.inventory.pop()
            r.until=time.monotonic()-1
            with self.assertRaises(ValueError):action()

    @unittest.skipUnless(shutil.which('awk'),'host awk needed')
    def test_reduce_only_one_matching_user_and_focus(self):
        window='  mCurrentFocus=Window{c8f1 u0 '+TARGET+'/.Main}'
        app='  mFocusedApp=ActivityRecord{4f1 u0 '+TARGET+'/.Main t99}'
        for lines,success in [
            ([window,app],True),([app],False),([window],False),([window,window,app],False),
            ([window,app,app],False),([window,app.replace('u0','u10')],False),
            ([window.replace('u0','u10'),app],False),([window,'mFocusedApp=null'],False),
            ([window.replace(TARGET,TARGET+'.other'),app],False),
            ([window,app.replace(TARGET,'other.app')],False),
            (['mCurrentFocus=null',window,app],False),
        ]:
            with self.subTest(lines=lines):
                result=subprocess.run(['awk',_FOCUS_FILTER],input='\n'.join(lines)+'\n',
                    text=True,capture_output=True,timeout=2)
                self.assertEqual(result.returncode,0 if success else 1)
                self.assertEqual(result.stdout,'match\n' if success else '')
                self.assertEqual(result.stderr,'')

    def test_session_order_and_exact_payload(self):
        session='/session/opaque'
        owner=SimpleNamespace(state='started')
        bridge=SimpleNamespace(phase='opened',outer_session=session,thread=threading.get_ident(),owner=owner)
        with ExitStack() as stack:
            host,child=map(stack.enter_context,socket.socketpair())
            reader=Observations(bridge,host)
            def prepare(suffix,body=None):
                payload=json.dumps(body,separators=(',',':')).encode() if body is not None else b''
                return reader.prepare('POST' if body is not None else 'GET',session+suffix,payload)
            current='/appium/device/current_package'
            self.assertEqual(prepare(current),'focus')
            with self.assertRaises(ValueError):prepare('/appium/settings',_SETTINGS)
            reader.focused=True
            self.assertEqual(prepare('/appium/settings',_SETTINGS),'settings')
            with self.assertRaises(ValueError):prepare('/elements',_FIND)
            reader.configured=True
            self.assertEqual(prepare('/elements',_FIND),'inventory')
            for suffix,body in [('/source',None),('/screenshot',None),('/execute/sync',{}),
                      ('/appium/settings',_SETTINGS),('/appium/settings',{'settings':{}}),
                      ('/elements',dict(_FIND,value='new UiSelector()')),
                      ('/elements',dict(_FIND,extra=True)),(current,{}),('/back',{})]:
                with self.assertRaises(ValueError):prepare(suffix,body)
            with self.assertRaises(ValueError):
                reader.prepare('GET','/session/other'+current,b'')
            owner.state='terminal'
            with self.assertRaises(ValueError):prepare(current)
            child.setblocking(False)
            with self.assertRaises(BlockingIOError):child.recv(1)
