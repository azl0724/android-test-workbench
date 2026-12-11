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
