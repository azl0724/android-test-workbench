"""Formal CLI; real detached Darwin process, synthetic authority and guest."""
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import shutil
import socket
import sys
import unittest
from unittest.mock import patch

import test_driver_entry as entry
from test_peer_bridge import Endpoint, Ticket, TARGET, POST, DELETE
from test_station_deployment import enroll
from workbench.cli import execute, fingerprint
from workbench.owned_adb import _Endpoint
from workbench.sealed_listener import SealedListener
from helper_terminal_fixture import owned_end


def setup_case(stack):
    fixture=entry.EntryTests()
    fixture.setUp()
    stack.callback(fixture.doCleanups)
    fixture.package=fixture.profile['package']=fixture.task['package']=TARGET
    fixture.profile.update(serial='synthetic',navigation=[['content-desc','Help']])
    fixture.task['start']['mode']='observed_home'
    fixture.write()
    return fixture


class ObservedHomeTests(unittest.TestCase):
    def test_unique_home_aliases_do_not_grant_another_node(self):
        from workbench.driver_entry import ScopedLegacyDevice
        from workbench.explore import _screen
        from types import SimpleNamespace
        with ExitStack() as stack:
            f=setup_case(stack)
            device=ScopedLegacyDevice(TARGET,f.p,f.t,f.root/'private')
            node={'package':TARGET,'resource-id':'title','content-desc':'Help',
                  'text':None,'clickable':True,'enabled':True,'checkable':False}
            nodes=[('one',node)]
            device.observer=SimpleNamespace(nodes=nodes,snapshot=lambda:{},last_links={})
            source=device.source()
            self.assertNotIn('None',source)
            self.assertEqual(_screen(source,TARGET).entries[0].step,{'tap':{'id':'title'}})
            def candidates():
                screen=_screen(device.source(),TARGET,preferred_entry=device.observed_entry)
                return [e.step for e in screen.entries if not e.reason and device.observed_entry(e.step)]
            self.assertEqual(candidates(),[{'tap':{'desc':'Help'}}])
            nodes.append(('two',dict(node,clickable=False,**{'resource-id':'another'})))
            self.assertEqual(candidates(),[])
            nodes.pop()
            node['text']='Delete'
            self.assertEqual(candidates(),[])
            node['text']=None
            node['content-desc']='Other'
            self.assertEqual(candidates(),[])

    def test_missing_authority_never_falls_back(self):
        with ExitStack() as stack:
            f=setup_case(stack)
            stack.enter_context(patch.dict(os.environ,HOME=str(f.root)))
            for fn in ('verify_code','verify_toolchain'):
                stack.enter_context(patch('workbench.driver_session.'+fn))
            owner=stack.enter_context(patch('workbench.run_resource.host_owner'))
            runtime=stack.enter_context(patch('workbench.driver_session.ManagedAppium'))
            code,path=execute(f.args())
            self.assertEqual(code,2)
            self.assertEqual(json.loads((path/'report.json').read_bytes())['errors'],
                             ['helper_live_verifier_unavailable: no session created'])
            owner.assert_not_called()
            runtime.assert_not_called()

    def test_observation_does_not_invent_a_restart_or_a_return(self):
        from workbench.explore import explore
        from workbench.cli import status
        class Current:
            observed_home=True
            def observe_home(self):
                return ('<hierarchy><node package="example.app" text="Settings" clickable="true"/>'
                        '<node package="example.app" text="Help" clickable="true"/></hierarchy>')
            def observed_entry(self,step):
                return step=={'tap':{'text':'Help'}}
            def tap(self,selector):
                return {'dispatch_id':'http-4'}
            def source(self):
                return '<hierarchy><node package="example.app" text="Detail"/></hierarchy>'
            def observed_return(self):
                raise ValueError('unverified')
        result=explore(Current(),'example.app',max_pages=2,max_depth=1,max_actions=1)
        self.assertEqual(result['summary']['navigation_operations'],2)
        first,second=result['coverage'][:2]
        self.assertEqual(first['status'],'blocked')
        self.assertEqual(second['action_receipt']['dispatch_id'],'http-4')
        self.assertIsNone(second['return_observation']['home_observed'])
        self.assertEqual(status(dict(errors=[],environment={'start_mode':'observed_home'},
                                     exploration=result)),2)

    def test_first_run_exact_limits_and_single_expect(self):
        from workbench.driver_entry import ScopedLegacyDevice
        with ExitStack() as stack:
            f=setup_case(stack)
            device=ScopedLegacyDevice(TARGET,f.p,f.t,f.root/'private')
            args=f.args()
            args.max_actions=40
            with self.assertRaisesRegex(ValueError,'driver_observed_action_scope'):
                device.validate_start(args,[])
            args.max_pages,args.max_depth,args.repeats=2,1,1
            for n in (0,1):
                args.max_actions=n
                device.validate_start(args,[])
            args.command='retest'
            rule=dict(steps=[{'expect':{'desc':'home'}}])
            device.validate_start(args,[rule])
            for rules in ([],[rule,rule],[dict(steps=[{'back':True}])]):
                with self.assertRaisesRegex(ValueError,'driver_observed_rule_scope'):
                    device.validate_start(args,rules)

    def test_observed_scope_before_runtime(self):
        with ExitStack() as stack:
            fixture=setup_case(stack)
            with patch('workbench.driver_session.verify_code') as runtime:
                for extra in (['--repeats','2'],['--max-actions','2'],['--max-actions','1']):
                    code,folder=execute(fixture.args(extra=extra))
                    self.assertEqual(code,2)
                    self.assertIn('driver_observed_',json.loads((folder/'report.json').read_bytes())['errors'][0])
                runtime.assert_not_called()

    @unittest.skipUnless(sys.platform=='darwin' and os.getenv('WB_HOST_DRIVER_RUNTIME') and
                         os.getenv('WB_HOST_DRIVER_CANDIDATE') and shutil.which('node'),'pinned Darwin runtime')
    def test_owned_cli(self):
        for command,mode in (('run','nav-discover'),('run','home'),('retest','home'),
                             ('retest','wrong-start'),('run','wrong-session'),('run','wrong-peer'),
                             ('retest','wrong-home'),('run','missing-terminal'),
                             ('run','nav-missing-return'),('run','busy-before'),('retest','busy-after')):
            with self.subTest(command=command,mode=mode),ExitStack() as stack:
                self.exercise(stack,command,mode)

    @unittest.skipUnless(sys.platform=='darwin' and os.getenv('WB_HOST_DRIVER_RUNTIME') and
                         os.getenv('WB_HOST_DRIVER_CANDIDATE') and shutil.which('node'),'pinned Darwin runtime')
    def test_scoped_discovery(self):
        for mode in ('nav-alias-unique','nav-alias-duplicate','nav-alias-risk','nav-alias-drift'):
            with self.subTest(mode=mode),ExitStack() as stack:
                self.exercise(stack,'run',mode)

    @unittest.skipUnless(sys.platform=='darwin' and os.getenv('WB_HOST_DRIVER_RUNTIME') and
                         os.getenv('WB_HOST_DRIVER_CANDIDATE') and shutil.which('node'),'pinned Darwin runtime')
    def test_missing_navigation_reply(self):
        for mode in ('nav-no-tap-reply','nav-no-back-reply','nav-outer-interrupted'):
            with self.subTest(mode=mode),ExitStack() as stack:
                self.exercise(stack,'run',mode)

    @unittest.skipUnless(sys.platform=='darwin' and os.getenv('WB_HOST_DRIVER_RUNTIME') and
                         os.getenv('WB_HOST_DRIVER_CANDIDATE') and shutil.which('node'),'pinned Darwin runtime')
    def test_toggle_observation(self):
        for mode in ('nav-toggle-true','nav-toggle-missing','nav-toggle-late','nav-ref-select','nav-ref-final','nav-discover','diagnostic-closed'):
            with self.subTest(mode=mode),ExitStack() as stack:self.exercise(stack,'run',mode)

    @unittest.skipUnless(sys.platform=='darwin' and os.getenv('WB_HOST_DRIVER_RUNTIME') and
                         os.getenv('WB_HOST_DRIVER_CANDIDATE') and shutil.which('node'),'pinned Darwin runtime')
    def test_interrupted_action_receipts(self):
        for mode in ('nav-log-confirmed','nav-log-duplicate','nav-log-unsent','nav-log-double'):
            with self.subTest(mode=mode),ExitStack() as stack:self.exercise(stack,'run',mode)

    @unittest.skipUnless(sys.platform=='darwin' and os.getenv('WB_HOST_DRIVER_RUNTIME') and
                         os.getenv('WB_HOST_DRIVER_CANDIDATE') and shutil.which('node'),'pinned Darwin runtime')
    def test_action_receipt_boundaries(self):
        for mode in ('nav-log-sync','nav-log-intent','nav-log-part','nav-log-ordinary'):
            with self.subTest(mode=mode),ExitStack() as stack:self.exercise(stack,'run',mode)

    @unittest.skipUnless(sys.platform=='darwin' and os.getenv('WB_HOST_DRIVER_RUNTIME') and
                         os.getenv('WB_HOST_DRIVER_CANDIDATE') and shutil.which('node'),'pinned Darwin runtime')
    def test_interrupted_resync_through_finish(self):
        for mode in ('nav-log-nosync','nav-log-sync'):
            with self.subTest(mode=mode),ExitStack() as stack:self.exercise(stack,'run',mode)

    @unittest.skipUnless(sys.platform=='darwin' and os.getenv('WB_HOST_DRIVER_RUNTIME') and
                         os.getenv('WB_HOST_DRIVER_CANDIDATE') and shutil.which('node'),'pinned Darwin runtime')
    def test_managed_station_ticket(self):
        for command in ('run','retest'):
            for mode in ('managed-station','managed-unbind','managed-replay','managed-death'):
                with self.subTest(command=command,mode=mode),ExitStack() as stack:
                    self.exercise(stack,command,mode)

    def exercise(self,stack,command,mode):
        f=setup_case(stack)
        f.task['limits']={'max_seconds':60}
        if mode=='diagnostic-closed':
            import io
            sink=io.StringIO();sink.close()
            stack.enter_context(patch('sys.stderr',sink))
            stack.enter_context(patch('workbench.observed_html.render',side_effect=OSError('private diagnostic')))
        if mode=='wrong-home':
            f.task['start']['anchor']['id']='absent'
            f.profile['home_anchor'][1]='absent'
        stack.enter_context(patch.dict(os.environ,HOME=str(f.root)))
        f.profile['runtime'].update(runtime=os.environ['WB_HOST_DRIVER_RUNTIME'],
                                    candidate=os.environ['WB_HOST_DRIVER_CANDIDATE'],
                                    node=shutil.which('node'))
        f.write()
        rule=dict(id='home',name='Home',steps=[{'expect':{'desc':'home'}}])
        rules=f.root/'rules'
        rules.write_text(json.dumps(dict(rules=[rule])))
        old=f.root/'baseline'
        old.write_text(json.dumps(dict(schema=1,package=TARGET,issues=[
            dict(id='one',kind='business_assertion',rule_id='home')],rule_hashes={'home':fingerprint(rule)})))
        extra=['--rules',str(rules)]
        if command=='retest':extra+=['--report',str(old),'--issue','one']
        if mode.startswith('nav-'):extra=['--max-depth','1','--max-actions','1']
        args=f.args(command,extra)
        if mode=='nav-outer-interrupted':
            from workbench.peer_observation import Observations
            exchange=Observations._exchange
            def interrupt(reader,op,*args):
                value=exchange(reader,op,*args)
                if op=='back':
                    raise KeyboardInterrupt
                return value
            stack.enter_context(patch.object(Observations,'_exchange',interrupt))
        if mode.startswith('nav-log-'):
            from workbench.driver_entry import TransportLedger
            from workbench.peer_observation import Observations
            import signal
            append,prepare=TransportLedger.append,Observations.prepare
            physical=None
            def ledger(journal,kind,**data):
                nonlocal physical
                if kind=='intent' and data.get('command',{}).get('kind')=='back':
                    physical=data['dispatch_id']
                if mode in ('nav-log-sync','nav-log-nosync') and physical and kind=='terminal' and data['dispatch_id']==physical:
                    sync=os.fsync
                    once=True
                    def durable(fd):
                        nonlocal once
                        if not once and mode=='nav-log-nosync':
                            import errno
                            raise OSError(errno.EIO,'fixture resync failure')
                        sync(fd)
                        if once:
                            once=False
                            signal.raise_signal(signal.SIGINT)
                    with patch.object(os,'fsync',durable):return append(journal,kind,**data)
                if mode in ('nav-log-double','nav-log-ordinary') and physical and kind=='terminal':
                    if data['dispatch_id']==physical or data['dispatch_id'].startswith('semantic-'):
                        raise OSError('private-secondary')
                value=append(journal,kind,**data)
                if mode=='nav-log-intent' and kind=='intent' and data.get('operation')=='back':
                    signal.raise_signal(signal.SIGINT)
                if mode in ('nav-log-confirmed','nav-log-duplicate') and physical and kind=='terminal' and data['dispatch_id']==physical:
                    if mode=='nav-log-duplicate':append(journal,kind,**data)
                    signal.raise_signal(signal.SIGINT)
                return value
            def prep(reader,method,path,*args):
                result=prepare(reader,method,path,*args)
                if result=='back' and mode in ('nav-log-unsent','nav-log-double'):
                    signal.raise_signal(signal.SIGINT)
                return result
            stack.enter_context(patch.object(TransportLedger,'append',ledger))
            stack.enter_context(patch.object(Observations,'prepare',prep))
            if mode=='nav-log-part':
                send=socket.socket.send
                def short(sock,frame,*args):
                    if frame.startswith(b'POST /session/uia2-7/back '):
                        guest.partial_back=True
                        send(sock,frame[:4],*args)
                        signal.raise_signal(signal.SIGINT)
                    return send(sock,frame,*args)
                stack.enter_context(patch.object(socket.socket,'send',short))
        guest=Endpoint(mode if mode.startswith('nav-') and mode!='nav-outer-interrupted' and
                       not mode.startswith('nav-log-') else 'nav-discover')
        guest.busy_at={'busy-before':'baseline','busy-after':'terminal'}.get(mode)
        if mode=='nav-log-ordinary':guest.mode='nav-no-back-reply'
        if mode=='nav-log-part':guest.mode='nav-partial-back'
        station=Ticket(mode)
        host=enroll(stack,f.root,station)
        if mode.startswith('managed-'):
            from workbench.station_runtime import ManagedStation
            from workbench import station_deployment as dep
            managed=ManagedStation(host)
            existing=host.imported.side_effect
            host.imported.side_effect=lambda name: managed if name==dep._NAME else existing(name)
            def inventory(endpoint,sock,tid,key,challenge,end):
                self.assertIs(endpoint,station.endpoint)
                self.assertEqual((sock.family,tid,key),(socket.AF_UNIX,7,station.key))
                if mode=='managed-replay' and hasattr(station,'watch'):
                    challenge=station.watch
                return station.measured_batch(challenge,end)
            station.installed_on=inventory

        @contextmanager
        def selection(serial,live,end,*,permit=None):
            station.selection_opened=True
            a,b=socket.socketpair()
            with a,b:
                if permit:
                    with permit(a,end):
                        a.sendall(b'select')
                    self.assertEqual(b.recv(6),b'select')
                yield a,dict(reply='OKAY',transport_id=7),lambda limit=None:None,os.getpid()

        @contextmanager
        def owned(lease,platform,end,*,sealed):
            assert sealed and lease.acquired
            if mode=='managed-unbind':station.unbind=None
            yield _Endpoint(None,selection,guest.measurement,guest.generation,('sealed-unix','c'*64),True)

        def bind(endpoint,sock,tid,end):
            station.endpoint=endpoint
            station.events.append('bind')
            return sock.family==socket.AF_UNIX and tid==7
        station.bind=bind
        # Synthetic Android observations only. No client IDs or dispatch nonces.
        def observe_android(op,end):
            station.events.append(op)
            events=owned_end(None,None,None)['events']
            for row in events[:4]:row[2]=station.key
            if op=='started':events=events[:6]
            else:events[6:8]=[['peer_delete','G']]
            if mode=='missing-terminal' and op=='terminal':events.pop()
            result=dict(instance=station.handle,endpoint=station.endpoint,lease=station.key,
                        transport=7,session='uia2-7',generation='G',events=events)
            if mode.startswith('managed-'):
                result['lifetime']=dict(challenge=station.watch,opened=1,started=2)
                if op=='terminal':result['lifetime'].update(deleted=3,dead=4)
                if op=='terminal' and mode=='managed-death':del result['lifetime']['dead']
            return result
        station.observe_android=observe_android
        station.observe=lambda *_:self.fail('unexpected legacy observation')
        stack.enter_context(patch('workbench.run_resource.host_owner',owned))
        if mode=='wrong-peer':
            stack.enter_context(patch('workbench.mac_guest_preflight._peer',return_value=-1))
        for module in ('driver_runtime','driver_session'):
            stack.enter_context(patch('workbench.'+module+'.verify_toolchain'))
        native=stack.enter_context(patch('workbench._mac_attended',create=True))
        native.console_session.return_value=1
        native.perform_run_resource.side_effect=lambda op:op._consume()
        code,folder=execute(args)
        data=json.loads((folder/'report.json').read_bytes())
        private=folder.with_name(folder.name+'-driver-private')
        self.assertEqual(host.activated,[command],data['errors'])
        if mode=='managed-unbind':
            self.assertEqual(code,2)
            self.assertFalse(getattr(station,'selection_opened',False))
            self.assertEqual(guest.requests,[])
            self.assertNotIn('bind',station.events)
            self.assertNotIn('launch',station.events)
            self.assertIn('release',station.events)
            return
        self.assertEqual(station.events.count('installed'),2,data['errors'])
        if mode in ('managed-replay','managed-death'):
            self.assertEqual(code,2)
            self.assertTrue(data['cleanup_status']['quarantined'])
            self.assertEqual(station.events.count('launch'),int(mode=='managed-death'))
            self.assertEqual(guest.requests,[] if mode=='managed-replay' else [POST,DELETE])
            if mode=='managed-death':
                self.assertTrue(data['cleanup_status']['delete_confirmed'])
                self.assertFalse(data['cleanup_status']['helper_terminal_verified'])
            self.assertNotIn(station.watch,json.dumps(data))
            return
        self.assertEqual(station.events[-2:],['unbind','release'],data['errors'])
        if mode in ('wrong-peer','busy-before'):
            self.assertEqual(code,2)
            self.assertEqual(guest.pair_checks,[] if mode=='wrong-peer' else ['baseline'])
            self.assertNotIn('launch',station.events)
            self.assertFalse(guest.requests)
            self.assertTrue(data['cleanup_status']['quarantined'])
            return
        self.assertEqual(station.events.count('launch'),1,data['errors'])
        self.assertEqual(guest.requests,[] if mode=='wrong-start' else [POST,DELETE],data['errors'])
        self.assertLessEqual(2+len(guest.services),SealedListener.CAPACITY) # version + selection
        if mode in ('nav-discover','nav-alias-unique'):
            self.assertEqual(2+len(guest.services)-len(guest.pair_checks),32)
        final=json.loads((private/'lifecycle-final.json').read_bytes())
        self.assertTrue(final['server_stopped'])
        if mode=='diagnostic-closed':
            self.assertEqual((code,data['exit_code'],guest.moves),(0,0,[]))
            self.assertEqual(data['validation']['coverage'][0]['status'],'passed')
            self.assertEqual(json.loads((folder/'report-errors.json').read_bytes()),
                             [dict(phase='observed_html',type='OSError')])
            self.assertFalse((folder/'observed-home.html').exists())
            self.assertNotIn('](observed-home.html)',(folder/'coverage.md').read_text())
            return
        if mode!='wrong-start':
            from workbench.observed_html import render
            html=(folder/'observed-home.html').read_text(encoding='utf-8')
            self.assertEqual(html,render(data))
            self.assertEqual(data['cleanup_status']['session'],data['observed_trace']['session'])
            self.assertIn(data['observed_trace']['session'],html)
            self.assertNotIn('uia2-7',html)
            if mode in ('wrong-session','missing-terminal','busy-after'):
                self.assertIn('租约隔离',html)
                self.assertNotIn('租约已确认清理',html)
                self.assertIn('助手终态待证',html)
                if mode=='missing-terminal':
                    self.assertIn('DELETE 已确认',html)
            elif not mode.startswith('nav-log-') and mode not in ('nav-missing-return','nav-no-tap-reply','nav-no-back-reply','nav-outer-interrupted'):
                self.assertIn('租约已确认清理',html)
                self.assertIn('助手终态已确认',html)
        self.assertEqual(guest.pair_checks, ['baseline'] if mode in ('wrong-start','wrong-session')
                         else ['baseline','terminal'])
        if mode in ('wrong-start','wrong-session','missing-terminal','busy-after'):
            self.assertEqual(code,2)
            self.assertTrue(data['cleanup_status']['quarantined'])
            self.assertFalse(final['clean_decision'])
            self.assertEqual('terminal' in station.events,mode=='missing-terminal')
            return
        trace=data['observed_trace']
        md=(folder/'coverage.md').read_text()
        self.assertIn('同会话观察顺序',md)
        self.assertFalse(list(folder.rglob('*.png')))
        events=trace['events']
        actions=[e for e in events if e['kind']=='acknowledged']
        uncertain=[e for e in events if e['kind']=='execution_unknown']
        if mode.startswith('nav-log-'):
            self.assertEqual(code,2)
            if mode=='nav-log-ordinary':
                self.assertEqual(data['errors'][0],'execution_unknown')
                row=data['exploration']['coverage'][0]['return_observation']
                self.assertEqual(row,{'home_observed':None,'error':'execution_unknown'})
                self.assertEqual([d['phase'] for d in data['cleanup_errors'][:2]],['http_terminal','semantic_terminal'])
                for output in (md,html):self.assertIn('返回动作首错：execution_unknown',output)
            else:self.assertEqual(data['errors'],['KeyboardInterrupt'])
            sent=mode in ('nav-log-confirmed','nav-log-duplicate','nav-log-sync','nav-log-nosync','nav-log-ordinary')
            self.assertEqual(guest.moves,['tap','back'] if sent else ['tap'])
            last=events[-1]
            self.assertEqual((last['operation'],last['next_observation']),('back',None))
            expected={'nav-log-confirmed':('acknowledged','获确认'),'nav-log-duplicate':('execution_unknown','动作结果未知')}
            expected.update({'nav-log-sync':expected['nav-log-confirmed'],'nav-log-ordinary':expected['nav-log-duplicate'],
                             'nav-log-nosync':expected['nav-log-duplicate'],
                             'nav-log-part':expected['nav-log-duplicate']})
            kind,label=expected.get(mode,('not_sent','下游动作未发送'))
            self.assertEqual(last['kind'],kind)
            for output in (html,md):
                self.assertIn(label,output)
                self.assertIn(last['dispatch_id'] or '无动作 HTTP 编号',output)
            if mode in ('nav-log-confirmed','nav-log-sync'):
                self.assertIn('返回获确认',html)
                self.assertIn('后续页面待证',html)
            else:self.assertNotIn('返回获确认',html)
            if mode in ('nav-log-duplicate','nav-log-part','nav-log-ordinary','nav-log-nosync'):
                self.assertTrue(data['cleanup_status']['quarantined'])
            if mode in ('nav-log-nosync','nav-log-sync'):
                rows=[json.loads(line) for line in (private/'journal.jsonl').read_bytes().splitlines()]
                self.assertEqual(rows[-1]['kind'],'finish')
                if mode=='nav-log-nosync':
                    self.assertIn(dict(phase='journal_resync',type='OSError',reason='journal_resync_failed'),
                                  data['cleanup_errors'])
                self.assertEqual([r['event_seq'] for r in rows],list(range(1,len(rows)+1)))
            if mode=='nav-log-part':
                self.assertEqual(last['downstream_write'],'unknown')
                self.assertEqual(guest.observed.count('incomplete-back-frame'),1)
            if mode=='nav-log-double':
                self.assertEqual([v['phase'] for v in data['cleanup_errors']],['http_terminal','semantic_terminal'])
                self.assertEqual(data['observed_trace']['accounting_errors'],data['cleanup_errors'])
                self.assertNotIn('private-secondary',json.dumps(data))
            return
        if mode.startswith(('nav-toggle-','nav-ref-')):
            self.assertEqual((code,guest.moves,actions,uncertain),(2,[],[],[]))
            self.assertTrue(data['exploration']['coverage'])
            self.assertEqual(data['exploration']['coverage'][0]['status'],'blocked')
            if mode.startswith('nav-ref-'):
                self.assertIn('driver_observed_element_changed',data['exploration']['coverage'][0]['reason'])
            return
        if mode in ('nav-no-tap-reply','nav-no-back-reply','nav-outer-interrupted'):
            expected=['tap'] if mode=='nav-no-tap-reply' else ['tap','back']
            self.assertEqual((code,guest.moves),(2,expected))
            self.assertTrue(data['cleanup_status']['quarantined'])
            self.assertFalse(final['clean_decision'])
            self.assertEqual([e['operation'] for e in actions],expected[:-1])
            event,=uncertain
            self.assertEqual(event,events[-1])
            self.assertEqual(event['operation'],expected[-1])
            self.assertEqual(event['source_observation'],events[-2]['seq'])
            self.assertEqual(events[-2]['kind'],'snapshot')
            self.assertEqual(event['downstream_write'],'complete')
            self.assertIs(event['inner_acknowledged'],mode=='nav-outer-interrupted')
            self.assertIsNone(event['next_observation'])
            ledger=[json.loads(line) for line in (private/'journal.jsonl').read_bytes().splitlines()]
            terminal,=[r['data'] for r in ledger if r['kind']=='terminal' and
                       r['data']['dispatch_id']==event['dispatch_id']]
            self.assertEqual(terminal['status'],'execution_unknown')
            for output in (html,md):
                self.assertIn('下游请求已写入，动作结果未知',output)
                self.assertIn('内层回执已核' if mode=='nav-outer-interrupted' else '内层回执待证',output)
                self.assertIn(event['dispatch_id'],output)
                self.assertNotIn('返回获确认',output)
            self.assertIn('租约隔离',html)
            return
        self.assertFalse(uncertain)
        if mode in ('nav-alias-duplicate','nav-alias-risk','nav-alias-drift'):
            self.assertEqual((code,guest.moves,actions),(2,[],[]))
            rows=data['exploration']['coverage']
            self.assertEqual(len(rows),2 if mode=='nav-alias-duplicate' else 1)
            self.assertTrue(all(row['status']=='blocked' for row in rows))
            expected={'nav-alias-duplicate':'入口不在本轮导航范围','nav-alias-risk':'可能改变业务数据',
                      'nav-alias-drift':'driver_observed_source_changed'}
            for row in rows:self.assertIn(expected[mode],row['reason'])
            return
        if mode.startswith('nav-'):
            self.assertEqual(guest.moves,['tap','back'])
            self.assertEqual([e['operation'] for e in actions],guest.moves)
            self.assertTrue(events[0]['home_verified'])
            for e in actions:
                self.assertIn(e['dispatch_id'],md)
                self.assertIn(e['dispatch_id'],html)
                self.assertEqual(e['source_observation'],e['seq']-1)
                self.assertEqual(e['cause'],'unverified')
            self.assertNotEqual(events[actions[0]['next_observation']-1]['page'],events[0]['page'])
            if mode=='nav-missing-return':
                self.assertEqual(code,2)
                self.assertIsNone(actions[-1]['next_observation'])
                self.assertIn('后续页面待证',md)
                self.assertIn('后续页面待证',html)
                self.assertIn('租约隔离',html)
                self.assertEqual(events[-1],actions[-1])
                return
            self.assertTrue(events[-1]['home_verified'])
            self.assertIn('点击获确认',html)
            self.assertIn('返回获确认',html)
            self.assertIn('href="#s'+str(events[-1]['seq'])+'"',html)
            for event in events:
                if event['kind']=='snapshot':
                    self.assertIn(event['sha256'],html)
            self.assertEqual(events[actions[-1]['next_observation']-1]['page'],events[0]['page'])
        else:
            self.assertFalse(actions)
        self.assertEqual(code,2 if mode=='wrong-home' else 0,data['errors'])
        self.assertEqual(final['server_returncode'],0)
        self.assertTrue(final['clean_decision'] and final['cleanup_acknowledged'])
        self.assertEqual(station.events[-4:],['exit','terminal','unbind','release'])
        self.assertEqual(data['environment']['start_mode'],'observed_home')
        if mode in ('nav-discover','nav-alias-unique'):
            self.assertEqual(data['exploration']['coverage'][0]['path'],[{'tap':{'desc':'Help'}}])
            self.assertEqual(data['exploration']['coverage'][0]['label'],'Help')
            self.assertIn('无断言结果记录',html)
            self.assertEqual(guest.moves,['tap','back'])
            self.assertEqual(len(data['exploration']['pages']),2)
            seen=data['exploration']['coverage'][0]['return_observation']
            tap=data['exploration']['coverage'][0]['action_receipt']
            self.assertEqual(tap['session'],trace['session'])
            self.assertEqual(tap['dispatch_id'],actions[0]['dispatch_id'])
            self.assertEqual(seen['receipt']['dispatch_id'],actions[1]['dispatch_id'])
            self.assertEqual(tap['session'],seen['receipt']['session'])
            self.assertNotEqual(tap['dispatch_id'],seen['receipt']['dispatch_id'])
            self.assertTrue(seen['home_observed'])
            self.assertEqual(seen['cause'],'unverified')
        else:
            self.assertEqual(guest.moves,[])
            row,=data['validation']['coverage']
            if mode=='wrong-home':
                self.assertIn('断言受阻',html)
                self.assertEqual(row['status'],'blocked')
                self.assertNotIn('assertions',row['attempts'][0])
                return
            self.assertEqual(row['status'],'passed')
            self.assertIn('首页断言匹配',html)
            row['attempts'][0]['assertions'][0]['receipt']['session']='f'*64
            self.assertIn('断言回执待核',render(data))
            self.assertEqual(row['attempts'][0]['steps'][0],'核对当前首页（未重启）')
            self.assertEqual(len(row['attempts'][0]['assertions']),1)
