"""No SDK or device: exercise the exact output reducer and session command set."""
from contextlib import ExitStack
import json
import shutil
import socket
import subprocess
import threading
import unittest
from types import SimpleNamespace

from workbench.peer_observation import Observations, TARGET, _FOCUS_FILTER, _SETTINGS, _FIND


class ObservationTests(unittest.TestCase):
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
