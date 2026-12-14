"""CLI + real DeadlineHTTP counter and parser; synthetic wire, no listener or issuer."""
from contextlib import contextmanager, redirect_stdout
import copy
import io
import json
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import test_once_scope as scope
from workbench.cli import execute, main
from workbench.observed_html import render
from workbench.observed_trace import page_evidence
from workbench.peer_observation import Observations, TARGET
from workbench.station_deployment import _Deployment
from workbench.ui_elements import ELEMENT, FIELDS, decode_elements, fingerprint
from workbench.ui_http import DeadlineHTTP


class BudgetTests(unittest.TestCase):
    def run_case(self, fault=None, *, legacy=False):
        case=scope.OnceScopeTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        f=case.f
        if legacy:
            del f.profile['operation_scope'],f.task['operation_scope']
            f.profile['allowed_operations'].append('restart')
            f.task['limits']['max_actions']=28
        if fault=='binding':
            f.task['authorization_ref']='other'
        f.write()
        calls=[]
        station=object.__new__(_Deployment)
        object.__setattr__(station,'navigation',(('content-desc','home'),(('content-desc','Help'),)))
        owner=SimpleNamespace(state='started',plan=SimpleNamespace(station=station))
        bridge=Mock(thread=threading.get_ident(),phase='opened',outer_session='/session/inner',owner=owner)
        reader=bridge.observations=Observations(bridge,None)

        def node(name,button):
            fields={'attribute/'+k:None for k in FIELDS}
            fields.update({ELEMENT:'ref-'+name, 'attribute/package':TARGET,
                           'attribute/content-desc':name,'attribute/clickable':button,
                           'attribute/displayed':True,'attribute/enabled':True,
                           'attribute/checkable':False,'attribute/scrollable':False})
            return fields

        def exchange(op,wire,nonce,end,delivery):
            if op=='settings':
                reader.configured=True
            elif op=='inventory':
                reader.inventory=decode_elements(wire.value['value'],TARGET,100)
                reader.until=time.monotonic()+2
            elif op.startswith('tap:'):
                reader.source=fingerprint([n for _,n in reader.inventory])
            elif op=='focus' and reader.source and reader.inventory:
                reader.arrival=fingerprint([n for _,n in reader.inventory])
            elif op=='back':
                reader.returned=True
            if fault=='expired' and op=='focus' and calls.count('elements')==2:
                reader.until=time.monotonic()-1
            reader.focused=op=='focus'
            if fault=='reader' and op=='focus' and calls.count('elements')==2:
                bridge.observations=copy.copy(reader)
            return wire.value
        reader.exchange=exchange

        class Wire:
            def __init__(self,*args):pass
            def connect(self,*args):pass
            def settimeout(self,*args):pass
            def setblocking(self,*args):pass
            def close(self):pass
            def send(self,wire):
                method,path,_=wire.split(b'\r\n',1)[0].decode().split()
                name=path.split('/')[-1] if method!='DELETE' else 'DELETE'
                calls.append(name)
                value=None
                if name=='session':
                    value={'sessionId':'inner'}
                elif name=='current_package':
                    value=TARGET
                    if fault=='foreign' and calls.count('elements')==2:value='other'
                    if fault=='last' and calls.count('elements')==7:value='other'
                elif name=='elements':
                    value=([node('Detail',False)] if 'click' in calls and 'back' not in calls else
                           [node('home',False),node('Help',True)])
                    if fault=='changed' and calls.count(name)==3:value[-1][ELEMENT]='different'
                elif fault=='lost' and name=='click':
                    raise OSError('synthetic unknown')
                self.value={'value':value}
                return len(wire)
            def makefile(self,*args):
                body=json.dumps(self.value).encode()
                return io.BytesIO(b'HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n'%len(body)+body)

        @contextmanager
        def session(profile,limits,root,journal):
            h=DeadlineHTTP('http://127.0.0.1:4723',journal,limits['max_seconds'],limits['max_actions'])
            h.peer_bridge=bridge
            h.resource_guard=lambda end:end
            with patch('workbench.ui_http.socket',SimpleNamespace(socket=Wire,AF_INET=2,SOCK_STREAM=1)):
                try:
                    reply=h.request('POST','/session',{'capabilities':{}},category='recovery')
                    sid=reply['value']['sessionId']
                    try:
                        yield h,sid,dict(clean=True,cleanup_status=dict(session=fingerprint(sid)))
                    finally:
                        reply=h.request('DELETE','/session/'+sid,cleanup=True,category='cleanup')
                        self.assertEqual((reply,h.cleanup_exchange[-1]),({'value':None},200))
                finally:
                    h.close()

        with patch('workbench.device_lease.DeviceLease.inspect_prior_state',return_value='synthetic'), \
             patch('workbench.driver_entry.owned_session',session):
            code,folder=execute(case.args())
        data=json.loads((folder/'report.json').read_bytes())
        self.assertEqual(code,data['exit_code'])
        if fault=='binding':
            self.assertEqual((code,calls),(2,[]))
            return
        self.assertEqual((calls[0],calls[-1]),('session','DELETE'))
        self.assertEqual((calls.count('session'),calls.count('DELETE')),(1,1))
        if fault:
            self.assertEqual(code,2)
            self.assertEqual(calls.count('click'),int(fault in ('lost','last')))
            self.assertEqual(calls.count('back'),int(fault=='last'))
            if fault in ('expired','foreign','reader'):
                self.assertEqual(calls.count('elements'),2)
            if fault=='last':
                self.assertEqual(calls[-3:],['elements','current_package','DELETE'])
            self.assertNotEqual(data['page_evidence']['back']['outcome'],'home_observed')
            return
        self.assertEqual(code,0,(calls,data['exploration']['coverage'][0].get('return_observation')))
        self.assertEqual(len(calls)-1,28 if legacy else 27)
        self.assertEqual([calls.count(name) for name in ('current_package','elements','settings','click','back')],
                         [17 if legacy else 16,7,1,1,1])
        self.assertEqual(calls[-3:],['elements','current_package','DELETE'])
        index=data['page_evidence']
        self.assertEqual([index[k]['observation'] for k in ('first_screen','first_navigation','back')],[1,5,9])
        self.assertEqual(index['back']['outcome'],'home_observed')
        observed=(folder/'observed-home.html').read_text()
        self.assertEqual(observed,render(data))
        original=(folder/'report.html').read_bytes()
        (folder/'report.html').rename(folder/'immediate.html')
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(['report',str(folder/'report.json')]),0)
        self.assertEqual(original,(folder/'report.html').read_bytes())
        return data

    def test_count_from_creation(self):
        data=self.run_case()
        events=data['observed_trace']['events']
        self.assertEqual(events[1]['links']['after'],events[2]['links']['before'])
        self.assertEqual(events[2]['links']['shared_focus'],'selection')
        self.assertEqual(events[8]['links']['after'],'http-27')
        for change in ('scope','removed','other','later','session'):
            bad=copy.deepcopy(data)
            rows=bad['observed_trace']['events']
            if change=='scope':del bad['environment']['operation_scope']
            if change=='removed':del rows[2]['links']['shared_focus']
            if change=='other':rows[2]['links']['before']='http-8'
            if change=='later':rows[5]['links']['shared_focus']='selection'
            if change=='session':rows[2]['session']='other'
            self.assertEqual(page_evidence(bad),dict(status='inconsistent_evidence'))

    def test_regular_scope_separate_guards(self):
        self.run_case(legacy=True)

    def test_wrong_station_intent_stops_before_http(self):
        from workbench.local_run_provider import Preparation
        from workbench import device_lease
        case=scope.OnceScopeTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        station=object.__new__(_Deployment)
        for name,value in dict(final=object(),observed_caps='a'*64,intent='b'*64).items():
            object.__setattr__(station,name,value)
        plan=Preparation(station,'synthetic','other',0,0)
        with (patch.object(device_lease,'operator_root',return_value=case.f.root),
              patch('workbench.driver_session.verify_code'),patch('workbench.driver_session.verify_toolchain'),
              patch('workbench.driver_session.prepare_run_channel',return_value=plan),
              patch('workbench.device_lease.DeviceLease.__enter__') as acquire,
              patch.object(DeadlineHTTP,'request') as send):
            code,folder=execute(case.args())
        self.assertEqual(code,2)
        self.assertIn('driver_once_station_binding',(folder/'report.json').read_text())
        acquire.assert_not_called()
        send.assert_not_called()

    def test_denials_and_no_replay(self):
        for fault in ('binding','foreign','expired','reader','changed','lost','last'):
            with self.subTest(fault=fault):self.run_case(fault)
