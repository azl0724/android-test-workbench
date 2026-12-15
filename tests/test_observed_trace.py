import hashlib
import json
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import Mock

from workbench.observed_trace import ObservedTrace
from workbench.ui_android import AndroidExplorerTransport
from workbench.ui_elements import ELEMENT, FIELDS
from workbench.ui_observation import ScopedObserver
from workbench.report import _trace_lines


class TraceTests(unittest.TestCase):
    def test_sync_interrupt_reseals_same_row_without_another_dispatch(self):
        import os, tempfile
        from pathlib import Path
        from unittest.mock import patch
        from workbench.driver_entry import TransportLedger
        for reseal in (True,False):
            with self.subTest(reseal=reseal), tempfile.TemporaryDirectory() as directory:
                journal=TransportLedger(Path(directory))
                real_sync=os.fsync
                calls=[]
                def sync(fd):
                    calls.append(fd)
                    if len(calls)==1:
                        real_sync(fd)
                        raise KeyboardInterrupt
                    if not reseal:raise OSError('private')
                    real_sync(fd)
                try:
                    with patch.object(os,'fsync',sync), self.assertRaises(KeyboardInterrupt) as err:
                        journal.append('terminal',status='completed',dispatch_id='http-2')
                    self.assertEqual(calls,[journal.stream.fileno()]*2)
                    self.assertEqual(journal.seq,int(reseal))
                    self.assertEqual(len((Path(directory)/'journal.jsonl').read_bytes().splitlines()),1)
                    if not reseal:self.assertEqual(err.exception.driver_cleanup_errors[0]['phase'],'journal_resync')
                    self.assertEqual(journal.finalize(),[])
                    rows=[json.loads(line) for line in (Path(directory)/'journal.jsonl').read_bytes().splitlines()]
                    self.assertEqual([(r['kind'],r['event_seq']) for r in rows],[('terminal',1),('finish',2)])
                    self.assertEqual(journal.seq,2 if reseal else 0)
                finally:journal.close()

    def test_only_one_matching_durable_navigation_counts(self):
        import tempfile
        from pathlib import Path
        from workbench.driver_entry import TransportLedger
        with tempfile.TemporaryDirectory() as directory:
            journal=TransportLedger(Path(directory))
            try:
                cursor=journal.navigation_cursor()
                journal.append('intent',layer='semantic',session='s',operation='back',dispatch_id='semantic-1')
                journal.append('intent',command={'kind':'back','session':'s'},dispatch_id='http-4')
                args=(cursor,'semantic-1','s','back','http-4',None)
                terminal=dict(dispatch_id='http-4',status='completed',http_status=200,
                              evidence={'acknowledged':True},transport_sent=True)
                self.assertFalse(journal.confirmed_navigation(*args))
                journal.append('terminal',**terminal)
                self.assertTrue(journal.confirmed_navigation(*args))
                for i,v in ((1,'semantic-2'),(2,'another-session'),(3,'tap'),(4,'http-5')):
                    changed=list(args); changed[i]=v
                    self.assertFalse(journal.confirmed_navigation(*changed))
                journal.append('terminal',**terminal)
                self.assertFalse(journal.confirmed_navigation(*args))
            finally:
                journal.close()

    def test_inner_delivery_is_not_execution(self):
        import socket
        import time
        from workbench.peer_observation import _uia
        from workbench.observed_html import render
        for mode in ('partial','lost','ack'):
            with self.subTest(mode=mode):
                client,peer=socket.socketpair()
                delivery={'dispatch_id':'http-7'}
                with client,peer:
                    def send(sock,frame,end,*,http=False):
                        if not http:
                            peer.sendall(b'OKAY')
                            return
                        if mode=='partial':
                            sock.sendall(frame[:4])
                            raise OSError('partial')
                        sock.sendall(frame)
                        if mode=='ack':
                            peer.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 44\r\n\r\n{"sessionId":"private-session","value":null}')
                        peer.shutdown(socket.SHUT_WR)
                    def action():
                        _uia(client,send,time.monotonic()+1,'private-session','tap:private-element',delivery)
                    if mode=='partial':
                        with self.assertRaises(OSError):action()
                        self.assertNotIn('downstream_write',delivery)
                        continue
                    if mode=='lost':
                        with self.assertRaises(ValueError):action()
                    else:action()
                    self.assertEqual(delivery.get('downstream_write'),'complete')
                    self.assertEqual(delivery.get('inner_acknowledged',False),mode=='ack')
                trace=ObservedTrace('private-session')
                node=dict.fromkeys(('clickable','enabled','displayed','scrollable'),True)
                trace.snapshot(Mock(nodes=[('private-element',node)],last_links={}), 'c'*64)
                trace.unconfirmed('tap','semantic-1',delivery)
                html=render(dict(observed_trace=trace.report))
                self.assertIn('下游请求已写入，动作结果未知',html)
                self.assertNotIn('点击获确认',html)
                self.assertNotIn('private-',html+json.dumps(trace.report))

    def test_private_view_filters_fields_and_separates_cleanup(self):
        from workbench.observed_html import render
        trace=ObservedTrace('raw-session')
        node=dict.fromkeys(('clickable','enabled','displayed','scrollable'),True)
        trace.snapshot(Mock(nodes=[('handle',node)],last_links={
            'before':'http-1','inventory':'http-2','after':'http-3'}),'a'*64)
        trace.acknowledged('back','semantic-1','http-4')
        state=dict(clean=True,quarantined=False,session=trace.report['session'],
                   delete_confirmed=True,delete_accepted=False,server_stopped=True,
                   watchdog_expired=False,helper_terminal_verified=True)
        data=dict(mode='run',exit_code=2,errors=['private message'],observed_trace=trace.report,
                  cleanup_status=state)
        html=render(data)
        self.assertIn('租约已确认清理',html)
        self.assertIn('后续页面待证',html)
        self.assertIn('退出码 2',html)
        self.assertIn('&lt;hierarchy',html)
        self.assertNotIn('private message',html)
        self.assertNotIn('raw-session',html)
        for change in [dict(session='b'*64),dict(delete_accepted=True),
                       dict(helper_terminal_verified=False),dict(quarantined=True)]:
            self.assertNotIn('租约已确认清理',render(dict(data,cleanup_status=state|change)))
        trace.events[0]['sha256']='f'*64
        self.assertNotIn('&lt;hierarchy',render(data))
        payload='<script>private-data</script>'
        trace.events[0].update(xml=payload,sha256=hashlib.sha256(payload.encode()).hexdigest())
        trace.events[1]['dispatch_id']=payload
        self.assertNotIn('private-data',render(data))
        self.assertIn('未展示 XML',render(data))

    def test_wire_confirmation_and_destination_are_independent(self):
        package='fixture.app'
        for mode in ('healthy','lost-ack','destination-interrupted','foreign'):
            with self.subTest(mode=mode):
                http=Mock()
                row={ELEMENT:'secret-handle',**{'attribute/'+k:'private-value' for k in FIELDS}}
                row.update({'attribute/package':package,'attribute/displayed':True,
                            'attribute/clickable':'true','attribute/enabled':False})
                calls=[]
                def request(method,path,*args,**kwargs):
                    calls.append(path)
                    http.last_completed_dispatch='http-'+str(len(calls))
                    if path.endswith('/back') and mode=='lost-ack':
                        raise KeyboardInterrupt
                    if path.endswith('/elements'):
                        if len(calls)>6:
                            if mode=='destination-interrupted':
                                raise KeyboardInterrupt
                            if mode=='foreign':
                                row['attribute/package']='elsewhere'
                        return {'value':[row]}
                    return {'value':package if method=='GET' else None}

                http.request.side_effect=request
                observer=ScopedObserver(http,'secret-session',package)
                observer.trace=trace=ObservedTrace('secret-session')
                adapter=AndroidExplorerTransport(http,observer,Mock())
                if mode=='healthy':
                    adapter.request('back')
                else:
                    with self.assertRaises(Exception if mode=='foreign' else KeyboardInterrupt):
                        adapter.request('back')
                self.assertEqual(sum(p.endswith('/back') for p in calls),1)
                self.assertEqual(len(trace.events),{'healthy':3,'lost-ack':1}.get(mode,2))
                evidence=json.dumps(trace.report)
                for secret in ('secret-handle','secret-session','private-value','elsewhere'):
                    self.assertNotIn(secret,evidence)
                initial=trace.events[0]
                xml=initial['xml']
                self.assertEqual(hashlib.sha256(xml.encode()).hexdigest(),initial['sha256'])
                self.assertEqual(ET.fromstring(xml)[0].attrib,
                                 dict(clickable='true',displayed='true',enabled='false'))
                self.assertEqual(initial['links']['inventory'],'http-4')
                md='\n'.join(_trace_lines(trace.report))
                if mode!='lost-ack':
                    self.assertEqual(trace.events[1]['dispatch_id'],'http-7')
                    self.assertEqual(trace.events[1]['next_observation'],3 if mode=='healthy' else None)
                    self.assertEqual('后续页面待证' in md,mode!='healthy')
                else:
                    self.assertNotIn('获确认',md)
