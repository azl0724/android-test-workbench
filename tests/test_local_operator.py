"""Isolated state machine coverage. No signing keys or device operations."""
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import Mock, patch
import os
import threading
import time
import unittest

from test_observed_home import setup_case
from workbench import local_operator as op, software_boot as sw
from workbench import station_deployment as dep
from workbench.owner_activation import Boot
from workbench.station_exchange import _BoundReservation
from workbench.station_runtime import IssuedTicket


class OperatorTests(unittest.TestCase):
    def setUp(self):
        f = self.f = setup_case(self.enterContext(ExitStack()))
        f.root.chmod(0o700)
        grant = op.PREFIX+'a'*64
        f.profile['allowed_operations'].remove('restart')
        f.profile.update(operation_scope='observed-home-once/1',authorization_ref=grant,
                         serial='192.0.2.1:1234')
        f.task.update(operation_scope='observed-home-once/1', data_scope='read_only',
                      authorization_ref=grant,limits=dict(max_seconds=60,max_actions=27))
        f.write()
        self.binding = (dep._sha(f.profile['serial'].encode()),f.package+'/.Main',grant)
        self.final = Mock(digest='b'*64,epoch=4,policy=('1'*64,'2'*64))
        self.key,_,self.grant = self.binding
        self.intent = op.inputs(self.binding,f.p,f.t)[1]
        self.plan = dep._Deployment(None,self.key,grant,b'public',('a','b'),self.final.policy,
                                   Mock(),'run',self.intent,os.getpid(),final=self.final)
        self.enterContext(patch.object(op,'operator_root',return_value=f.root.resolve()))
        self.enterContext(patch.object(dep,'_RELEASE_POLICY',{self.plan.policy}))
        self.enterContext(patch.object(dep,'load',return_value=self.plan))
        self.confirm = self.enterContext(patch.object(op,'_confirm'))
        for name in ('verify_code','verify_toolchain'):
            self.enterContext(patch('workbench.driver_runtime.'+name))
        self.issuer = SimpleNamespace(client=(os.getuid(),self.key,grant,b'public'),
            entry=(b'release',b'tag','run',self.intent,60000000000),final=self.final,
            roots=(b'\x04'+b'1'*64,b'\x04'+b'2'*64),stage='redeem',
            pin='0'*64,point=b'point',lock=threading.Lock(),_check=Mock())
        self.end = time.monotonic()+80

    def approve(self):
        return op.approve(self.binding,self.f.p,self.f.t)

    def test_confirmation_inputs(self):
        self.confirm.side_effect = ValueError('declined')
        with self.assertRaises(ValueError):self.approve()
        self.assertFalse(op._path(self.final).exists())
        self.confirm.reset_mock()
        self.f.profile['serial']='other'
        self.f.write()
        with self.assertRaises(ValueError):self.approve()
        self.confirm.assert_not_called()
        self.assertFalse(op.selected(sw.PREFIX+'external'))
        self.assertFalse(op.selected('hardware'))
        with self.assertRaises(ValueError):op.selected(op.PREFIX+'invalid')

    def test_private_pair_round_trip_and_no_authority(self):
        from scripts.stage_operator_build import prepare, bind_pair
        from workbench.driver_entry import load_scope
        directory=self.f.root/'prepared'
        prepare(directory,self.binding)
        serial=self.f.profile['serial']
        home=['resource-id','fixture:home']
        values=dict(runtime=self.f.profile['runtime'],port=8201,home=home,navigation=home)
        with self.assertRaises(ValueError):bind_pair(directory,self.binding,serial,**values)
        values['navigation']=['text','Fixture help']
        with self.assertRaises(ValueError):bind_pair(directory,self.binding,'other',**values)
        self.assertFalse((directory/'TASK').exists())
        digest=bind_pair(directory,self.binding,serial,**values)
        files=directory/'PROFILE',directory/'TASK'
        profile,limits=load_scope(self.f.package,*files)
        self.assertEqual(op.inputs(self.binding,*files)[1],digest)
        self.assertEqual(limits,dict(max_seconds=60,max_actions=27))
        self.assertNotIn('restart',profile['allowed_operations'])
        self.assertTrue(profile['_observed_home'])
        with self.assertRaises(ValueError):bind_pair(directory,self.binding,serial,**values)
        self.confirm.assert_not_called()
        self.assertFalse(op._path(self.final).exists())

    def test_initial_pair_has_no_selector_or_motion_grant(self):
        from scripts.stage_operator_build import prepare, bind_pair
        from workbench.driver_entry import ScopedLegacyDevice
        from workbench.observed_trace import FIRST_SCOPE
        folder=self.f.root/'first'
        binding=(*self.binding[:2],op.FIRST_PREFIX+'a'*64)
        prepare(folder,binding)
        values=dict(runtime=self.f.profile['runtime'],port=8201,home=[],navigation=[])
        intent=bind_pair(folder,binding,self.f.profile['serial'],**values)
        p,t=folder/'PROFILE',folder/'TASK'
        profile,expected=op.inputs(binding,p,t)
        self.assertEqual(intent,expected)
        self.assertEqual(profile['operation_scope'],FIRST_SCOPE)
        self.assertEqual(profile['allowed_operations'],['session','observe','cleanup'])
        self.assertEqual(profile['_invocation']['exploration'],[1,0,0])
        self.assertEqual(op._scope(self.final,self.key,binding[2],intent)[-2:],[6,[1,0,0]])
        with self.assertRaises(ValueError):op.inputs(self.binding,p,t)
        device=ScopedLegacyDevice(self.f.package,p,t,folder/'out')
        device.profile['_invocation']=profile['_invocation']
        device._check_once()
        for action in (device.back,device.rule_back,device.restart,lambda:device.tap({'text':'Help'})):
            with self.assertRaises(ValueError):action()
        self.confirm.assert_not_called()

    def test_offline_first_preselects_only_and_rechecks_original_inputs(self):
        from scripts import stage_operator_build as stage
        from workbench import device_lease,reader_config
        folder=self.f.root/'preselect'
        binding=(*self.binding[:2],op.FIRST_PREFIX+'a'*64)
        stage.prepare(folder,binding)
        runtime=folder/'paths'
        op._publish(runtime,dep._encode(self.f.profile['runtime']))
        with patch.object(reader_config,'load',return_value=(self.f.profile,{})), \
             patch.object(device_lease,'operator_root',return_value=self.f.root), \
             patch('workbench.local_first._idle') as idle:
            with self.assertRaises(ValueError):
                stage.candidate_first(folder,self.binding,None,runtime)
            idle.assert_not_called()
            idle.side_effect=ValueError('local_listener_busy_or_unknown')
            with self.assertRaisesRegex(ValueError,'local_listener_busy_or_unknown'):
                stage.candidate_first(folder,binding,None,runtime)
            self.assertFalse((folder/'PROFILE').exists())
            idle.side_effect=None
            intent=stage.candidate_first(folder,binding,None,runtime)
            profile,actual=op.inputs(binding,folder/'PROFILE',folder/'TASK')
            self.assertEqual(intent,actual)
            self.assertEqual(profile['system_port'],idle.call_args.args[0])
            self.assertNotIn(profile['system_port'],(0,4723,5037))
            self.assertEqual(profile['_invocation']['exploration'],[1,0,0])
            self.assertEqual(profile['allowed_operations'],['session','observe','cleanup'])
            self.assertFalse((folder/'current.json').exists())
            self.confirm.assert_not_called()

    def test_expiration_and_changed_epoch(self):
        self.approve()
        self.final.epoch += 1
        lookup=Mock()
        with self.assertRaises(ValueError):op.Current(self.issuer,lookup,self.end)
        self.final.epoch -= 1
        with patch.object(time,'time_ns',return_value=time.time_ns()+op.WINDOW):
            with self.assertRaises(ValueError):op.Current(self.issuer,lookup,self.end)
        lookup.assert_not_called()

    def test_console_pair_is_preparation_only_during_quarantine(self):
        import io
        from contextlib import redirect_stderr
        from scripts.stage_operator_build import prepare, bind_at_console
        from workbench import reader_config, device_lease
        directory=self.f.root/'candidate'
        prepare(directory,self.binding)
        profile=self.f.profile
        data=[profile['runtime'][name] for name in ('runtime','candidate','node','sdk','java')]
        data+=['8201','resource-id','fixture:anchor','text','Fixture help']
        denied=device_lease.LeaseBlocked('device_quarantined')
        with patch.object(reader_config,'load',return_value=(profile,{})), \
             patch.object(device_lease,'operator_root',return_value=self.f.root), \
             patch.object(device_lease.DeviceLease,'inspect_prior_state',side_effect=denied), \
             patch('sys.stdin.isatty',return_value=True),patch('sys.stdout.isatty',return_value=True), \
             patch.object(os,'tcgetpgrp',return_value=os.getpgrp()), \
             patch('builtins.input',side_effect=data),redirect_stderr(io.StringIO()) as err:
            bind_at_console(directory,self.binding,None)
            self.assertIn('device_quarantined',err.getvalue())
            with self.assertRaisesRegex(ValueError,'device_quarantined'):self.approve()
            self.confirm.assert_not_called()
            self.assertFalse(op._path(self.final).exists())

    def test_current_boot_certificate_and_revoke(self):
        self.approve()
        issuer=self.issuer
        calls=[]
        def lookup(tag,point):
            def emit(body,end):
                calls.append(body)
                return b'fixture-bytes'
            return emit
        cur=issuer.operator=op.Current(issuer,lookup,self.end)
        boot=issuer.activation=Boot(self.final,sw.pem(issuer.roots[0]),cur.end,software=True)
        self.enterContext(patch.object(dep,'_verify'))
        cur.activate(boot)
        with self.assertRaises(FileExistsError):
            other=Boot(self.final,sw.pem(issuer.roots[0]),cur.end,software=True)
            op.Current(issuer,lookup,self.end).activate(other)
        self.assertEqual(calls,[boot.body])
        row=[*dep._INTENT,issuer.pin,self.key,self.grant,'run',self.intent,os.getpid(),
             'c'*64,'d'*64,int((self.end-75)*1e9),int((self.end-21)*1e9),
             ['workbench.held-lease/1',os.getuid(),1,2,3,4,5,6,7]]
        issuer.body=dep._encode(row)
        local=issuer.local=sw.Reservation(issuer,lambda:(b'\x04'+b'3'*64,lookup(None,None)),
                                         None,issuer.body,b'fixture',self.end)
        with patch('workbench.custody_receiver._live'):
            cert=local.redeem(issuer,self.end)
            with self.assertRaises(ValueError):local.redeem(issuer,self.end)
        self.assertEqual(len(cert),273)
        self.assertEqual(calls[1:],[b'WBA2'+cert[4:],cert,sw.grant_body(cert)])
        self.assertFalse(list(self.f.root.glob('*.request')))
        op._path(self.final).unlink()
        with self.assertRaises(OSError):boot.check(self.end)
        self.assertEqual(boot.state,'closing')

    def test_only_redeemed_exact_transfer_once(self):
        key='c'*64
        claim=[None]*17
        claim[13],claim[16]=key,int((self.end+1)*1e9)
        raw=_BoundReservation(self.plan,b'body',b'proof',claim)
        lease=Mock(key=self.key,verification_key=key)
        lease.bind_station.return_value=(os.getuid(),1,2,3,4,5,6,7)
        ticket=IssuedTicket(raw,key,self.key,claim[16],['workbench.held-lease/1',*lease.bind_station()],
                            activation=b'fixture',original=raw.origin)
        c=Mock(lease=lease,authority=raw.origin,ticket=ticket,state='ready')
        c.plan.station=self.plan
        serial=self.f.profile['serial']
        with self.assertRaises(ValueError):op.Transfer(c,serial,self.end)
        self.plan.issued.acquire()
        raw.admitted=ticket.armed=True
        with self.assertRaises(ValueError):op.Transfer(c,'192.0.2.2:1234',self.end)
        t=op.Transfer(c,serial,self.end)
        path=self.f.root/'policy'
        path.write_bytes(t.policy)
        path.chmod(0o600)
        self.assertEqual(t.policy.count(b'allow network-outbound'),1)
        with t.launch(lease,path,self.end):pass
        with self.assertRaises(ValueError):
            with t.launch(lease,path,self.end):self.fail()
        another=op.Transfer(c,serial,self.end)
        with self.assertRaises(ValueError):
            with another.launch(lease,path,self.end):self.fail()
        raw.origin.revoke()
        with self.assertRaises(ValueError):
            with another.launch(lease,path,self.end):self.fail()

    def test_issuer_reserve_redeem_cancel_real_lease(self):
        self.run_issuer('healthy')

    def test_lease_lost_before_key_generation(self):
        self.run_issuer('reserve')

    def test_lease_lost_in_grant_callback(self):
        self.run_issuer('grant')

    def test_boot_closed_before_consumption(self):
        self.run_issuer('close')

    def test_operator_withdrawn_before_consumption(self):
        self.run_issuer('withdraw')

    def test_operator_replaced_before_consumption(self):
        self.run_issuer('replace')

    def test_lease_at_software_commit_boundaries(self):
        for external in (False,True):
            for phase in ('consume','signed','redeem','lost_reply','healthy'):
                with self.subTest(external=external,phase=phase):
                    case=OperatorTests()
                    try:
                        case.setUp()
                        case.run_issuer('boundary',external=external,phase=phase)
                    finally:
                        case.doCleanups()

    def run_issuer(self, fault, *, external=False, phase=None):
        from workbench import custody_issuer as ci, custody_receiver as rx
        from workbench import custody_service as service, device_lease as dl
        from workbench import deployment_identity as identity
        root=self.f.root.resolve()
        if external:
            self.grant=sw.PREFIX+'external-fixture'
            self.enterContext(patch.object(Boot,'await_approval',
                                           lambda boot,path:boot.approve(b'fixture')))
        public=sw.pem(b'\x04'+b'S'*64)
        release=b'release'
        scope=dep._sha(dep._encode([*dep._DOMAIN,dep._sha(public),self.key,self.grant]))
        policy=self.final.policy=(dep._sha(release),scope)
        self.final.images=(('workbench-host','a'*64,'b'*40),)
        for module,attr,value in [
            (dep,'_RELEASE_POLICY',{policy}), (dep,'_key_identity',lambda k,end:k),
            (dep,'_verify',Mock()),(identity,'verified',lambda *a,**kw:self.final),
            (ci,'_OWNER',{policy:(release,b'tag','run',self.intent,60_000_000_000)}),
            (ci,'_CLIENTS',{policy:(os.getuid(),self.key,self.grant,public)}),
            (service,'_LISTENERS',{policy:'fixture'}),(rx,'_JOURNALS',{policy:str(root/'journal')}),
            (dl,'operator_root',lambda:root),(rx,'operator_root',lambda:root),
            (sw,'_ROOTS',{policy:self.issuer.roots})]:
            self.enterContext(patch.object(module,attr,value))
        if not external:self.approve()
        events=[]
        body=ack=None
        def emit(message,end):
            events.append(message)
            if phase=='lost_reply' and message==ack:
                raise TimeoutError('receipt_unknown')
            if ((fault=='reserve' and message==body) or
                    (fault=='grant' and message.startswith(b'WBR2'))):
                lease.release()
            return b'fixture-bytes'
        create=Mock(return_value=(b'\x04'+b'T'*64,emit))
        issuer=ci.OwnerIssuer(policy,(lambda tag,key:emit,create),self.end)
        with dl.DeviceLease(self.f.profile['serial'],root) as lease:
            end=time.monotonic()+3
            body=dep._encode([*dep._INTENT,issuer.pin,self.key,self.grant,'run',self.intent,
                os.getpid(),lease.verification_key,'c'*64,int(end*1e9),int((end+50)*1e9),
                ['workbench.held-lease/1',*lease.bind_station()]])
            with lease.verification_claim('station:'+lease.verification_key,dep._sha(body),end,time.monotonic):
                if fault=='reserve':
                    with self.assertRaises(ValueError):issuer.reserve(body,end)
                    create.assert_not_called()
                    issuer.cancel(body,end)
                    return
                proof=issuer.reserve(body,end)
                create.assert_called_once()
                if phase:
                    local=issuer.local
                    ack=ci.station_receipt._message('redeem',body,proof)
                    if external:
                        cert=(local.expected+b'N'*32+(60000).to_bytes(4,'big')
                              +local.point+local.commitments)
                        local.response.write_bytes(b'WBA2'+cert[4:]+b'\x08fixture!'+cert+b'\x08fixture!')
                    original=local.check
                    released=[]
                    redemption_checks=[]
                    def validate(deadline):
                        original(deadline)
                        if released:return
                        if hasattr(issuer,'certificate') and not issuer.activation.lock.locked():
                            redemption_checks.append(True)
                        if ((phase=='consume' and local.consume is not None)
                            or (phase=='signed' and local.consume is None)
                            or (phase=='redeem' and len(redemption_checks)==2)):
                            released.append(True)
                            lease.release()
                    with patch.object(local,'check',validate):
                        if phase=='healthy':issuer.redeem(body,proof,end)
                        elif phase=='lost_reply':
                            with self.assertRaises(TimeoutError):issuer.redeem(body,proof,end)
                        else:
                            with self.assertRaises(ValueError):issuer.redeem(body,proof,end)
                            self.assertTrue(released)
                        with self.assertRaises(ValueError):issuer.redeem(body,proof,end)
                    counts=(sum(x.startswith(b'WBR2') for x in events),events.count(ack))
                    self.assertEqual(counts,(int(phase!='consume'),int(phase in ('healthy','lost_reply'))))
                    issuer.cancel(body,end)
                    self.assertEqual(issuer.stage,'cancelled')
                    return
                if fault!='healthy':
                    encode=sw.grant_body
                    def prepare(cert):
                        result=encode(cert)
                        path=op._path(self.final)
                        if fault=='close':issuer.activation.close(end)
                        elif fault=='withdraw':path.unlink()
                        elif fault=='replace':
                            other=path.with_suffix('.new')
                            op._publish(other,path.read_bytes())
                            other.replace(path)
                        return result
                    with patch.object(sw,'grant_body',prepare),self.assertRaises((ValueError,OSError)):
                        issuer.redeem(body,proof,end)
                    self.assertEqual([x[:4] for x in events[2:]],
                                     [b'WBA2',b'WBC2']+([b'WBR2'] if fault=='grant' else []))
                    issuer.cancel(body,end)
                    self.assertEqual(issuer.stage,'cancelled')
                    return
                issuer.redeem(body,proof,end)
                with self.assertRaises(ValueError):issuer.redeem(body,proof,end)
                issuer.cancel(body,end)
        self.assertEqual(issuer.stage,'cancelled')
        self.assertEqual([x[:4] for x in events[2:5]],[b'WBA2',b'WBC2',b'WBR2'])
        self.assertEqual(len(events),7)
