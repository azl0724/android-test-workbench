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

    def test_expiration_and_changed_epoch(self):
        self.approve()
        self.final.epoch += 1
        lookup=Mock()
        with self.assertRaises(ValueError):op.Current(self.issuer,lookup,self.end)
        self.final.epoch -= 1
        with patch.object(time,'time_ns',return_value=time.time_ns()+op.WINDOW):
            with self.assertRaises(ValueError):op.Current(self.issuer,lookup,self.end)
        lookup.assert_not_called()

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
        from workbench import custody_issuer as ci, custody_receiver as rx
        from workbench import custody_service as service, device_lease as dl
        from workbench import deployment_identity as identity
        root=self.f.root.resolve()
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
        self.approve()
        events=[]
        def emit(message,end):
            events.append(message)
            return b'fixture-bytes'
        issuer=ci.OwnerIssuer(policy,(lambda tag,key:emit,lambda:(b'\x04'+b'T'*64,emit)),self.end)
        with dl.DeviceLease(self.f.profile['serial'],root) as lease:
            end=time.monotonic()+3
            body=dep._encode([*dep._INTENT,issuer.pin,self.key,self.grant,'run',self.intent,
                os.getpid(),lease.verification_key,'c'*64,int(end*1e9),int((end+50)*1e9),
                ['workbench.held-lease/1',*lease.bind_station()]])
            with lease.verification_claim('station:'+lease.verification_key,dep._sha(body),end,time.monotonic):
                proof=issuer.reserve(body,end)
                issuer.redeem(body,proof,end)
                with self.assertRaises(ValueError):issuer.redeem(body,proof,end)
                issuer.cancel(body,end)
        self.assertEqual(issuer.stage,'cancelled')
        self.assertEqual([x[:4] for x in events[2:5]],[b'WBA2',b'WBC2',b'WBR2'])
        self.assertEqual(len(events),7)
