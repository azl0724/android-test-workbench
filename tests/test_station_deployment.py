"""Ephemeral synthetic authority only. Never installs a key or a provider."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
import fcntl
import json
import os
from pathlib import Path
from types import SimpleNamespace
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from local_station_fixture import Station
from workbench import station_deployment as deploy
from workbench.device_lease import DeviceLease
from workbench.local_run_provider import prepare


class Host:
    def __init__(self,home,station):
        self.station=station
        self.key=home/'fixture-only.key'
        self.ssl('genrsa','-out',str(self.key),'2048')
        self.public=self.ssl('rsa','-in',str(self.key),'-pubout')
        self.messages=[]
        self.activated=[]
        self.revoked=[]
        self.sign=lambda body: self.ssl('dgst','-sha256','-sign',str(self.key),data=body)

    def ssl(self,*args,data=None):
        return subprocess.run(['/usr/bin/openssl',*args],input=data,check=True,
                              capture_output=True,timeout=5).stdout

    def enrollment(self):
        return self.station.resource,self.station.grant,self.public

    def authorize(self,body,end):
        self.messages.append(json.loads(body))
        self.signature=self.sign(body)
        return self.signature

    def activate(self,body,signature,end):
        claim=json.loads(body)
        assert claim==self.messages[-1] and signature==self.signature
        assert claim[:7]==list(deploy._INTENT) and claim[8]==self.station.resource
        assert claim[9]==self.station.grant and claim[12]==os.getpid()
        self.activated.append(claim[10])
        self.station.key=claim[13]
        self.station.events.append('reserve')
        return self.station

    def revoke_reservation(self,resource,key,nonce,end):
        self.revoked.append((resource,key,nonce))
        return True


def enroll(stack,home,station,image='a'*64):
    host=Host(home,station)
    host.account=stack.enter_context(patch('workbench.device_lease.operator_root',
        return_value=home/'.local/state/android-test-workbench/device-leases'))
    pin=deploy._sha(deploy._encode([*deploy._DOMAIN,image,deploy._sha(host.public),
                                    station.resource,station.grant]))
    scope=deploy._sha(deploy._encode([*deploy._DOMAIN,deploy._sha(host.public),
                                      station.resource,station.grant]))
    release=home/'fixture-release.key'
    host.ssl('ecparam','-name','prime256v1','-genkey','-noout','-out',str(release))
    verifier=host.ssl('ec','-in',str(release),'-pubout')
    policy=(deploy._sha(verifier),scope)
    # Only replace the OS and external final image measurement in this fixture.
    from workbench import deployment_identity as ids
    final=ids.Identity('a'*64,1,policy,(),ids._BUILDS,(),(),())
    stack.enter_context(patch.object(ids,'for_host',return_value=final))
    body=deploy._encode([*deploy._RELEASE,*policy,image,pin])
    signature=host.ssl('dgst','-sha256','-sign',str(release),data=body)
    host.proof=(verifier,scope,pin,signature)
    host.paths=home/'fixture-host',home/'fixture-approval'
    for path in host.paths:path.write_bytes(b'isolated')
    stack.enter_context(patch.object(deploy,'_release_paths',return_value=host.paths))
    host.image=stack.enter_context(patch.object(deploy,'_image',return_value=image))
    modules={deploy._NAME:host,deploy._RELEASE_NAME:SimpleNamespace(approval=lambda: host.proof)}
    host.imported=stack.enter_context(patch.object(deploy,'_builtin',side_effect=modules.__getitem__))
    stack.enter_context(patch.object(deploy,'_RELEASE_POLICY',frozenset([policy])))
    return host


@unittest.skipUnless(Path('/usr/bin/openssl').is_file(),'host signature verifier')
class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.station=Station('healthy')
        self.profile=dict(serial='synthetic',package='com.pengyou.cloneapp',data_scope='read_only',
                          schema='android-ui-device/1',authorization_ref=self.station.grant,
                          _invocation={'command':'run'},_task_digest='b'*64)

    def test_release_signature_precedes_station_and_is_not_activation(self):
        host=enroll(self.enterContext(ExitStack()),self.home,self.station)
        verifier,scope,pin,signature=host.proof
        for case in ('foreign-image','replaced','scope','pin','signer','bad-proof','issuer','missing'):
            with self.subTest(case=case):
                host.imported.reset_mock()
                host.image.side_effect=None
                host.proof=(verifier,scope,pin,signature)
                if case=='foreign-image':host.image.side_effect=['b'*64]
                if case=='replaced':host.image.side_effect=['a'*64,'b'*64]
                if case=='scope':host.proof=(verifier,'f'*64,pin,signature)
                if case=='pin':host.proof=(verifier,scope,'f'*64,signature)
                if case=='signer':host.proof=(host.public,scope,pin,signature)
                if case=='bad-proof':host.proof=(verifier,scope,pin,signature[:-1])
                if case=='issuer':
                    body=deploy._encode([*deploy._RELEASE,deploy._sha(verifier),scope,'a'*64,pin])
                    host.proof=(verifier,scope,pin,host.sign(body))
                if case=='missing':host.proof=None
                with self.assertRaisesRegex(ValueError,'enrollment_unverified'):
                    prepare(self.profile)
                self.assertEqual([c.args[0] for c in host.imported.call_args_list],[deploy._RELEASE_NAME])
                self.assertFalse(host.messages)
        host.image.side_effect=None
        host.proof=(verifier,scope,pin,signature)
        plan=prepare(self.profile)
        self.assertFalse(host.messages)
        with DeviceLease('synthetic',host.account.return_value) as lease:
            host.sign=lambda _:signature
            with self.assertRaisesRegex(ValueError,'station_binding'):
                plan.station.reserve(lease,time.monotonic()+4)
        self.assertFalse(host.activated)

    def test_signed_wrong_enrollment_or_reused_key_stops_before_authorize(self):
        host=enroll(self.enterContext(ExitStack()),self.home,self.station)
        verifier,scope,pin,_=host.proof
        for case in ('wrong-pin','same-key'):
            with self.subTest(case=case):
                public=verifier if case=='wrong-pin' else host.public+b'\n'
                signed_pin='f'*64 if case=='wrong-pin' else pin
                policy=(deploy._sha(public),scope)
                body=deploy._encode([*deploy._RELEASE,*policy,'a'*64,signed_pin])
                key=self.home/'fixture-release.key' if case=='wrong-pin' else host.key
                host.proof=(public,scope,signed_pin,host.ssl('dgst','-sha256','-sign',str(key),data=body))
                with patch.object(deploy,'_RELEASE_POLICY',frozenset([policy])), \
                     self.assertRaisesRegex(ValueError,'enrollment_unverified'):
                    prepare(self.profile)
                self.assertEqual(host.imported.call_args.args,(deploy._NAME,))
                self.assertFalse(host.messages)

    def test_no_ambient_or_guest_enrollment(self):
        with patch.object(deploy,'_launcher') as launcher,patch.dict(os.environ,WB_STATION='test'):
            self.assertIsNone(deploy.load(dict(self.profile,station=self.station)))
            launcher.assert_not_called()
        with ExitStack() as stack:
            host=enroll(stack,self.home,self.station)
            for change in (dict(serial='other'),dict(authorization_ref='changed'),
                           dict(schema='workbench-guest-read/1')):
                with self.assertRaisesRegex(ValueError,'enrollment_unverified'):
                    prepare(dict(self.profile,**change))
            host.public+=b'\n'
            with self.assertRaisesRegex(ValueError,'enrollment_unverified'):prepare(self.profile)
            self.assertFalse(host.messages)

    def test_preflight_validates_release_and_separate_station_without_activation(self):
        host=enroll(self.enterContext(ExitStack()),self.home,self.station)
        host.custodian_linked=lambda:True
        with patch.object(sys,'builtin_module_names',sys.builtin_module_names+(deploy._NAME,)):
            self.assertEqual(deploy.deployment_preflight()['status'],'enrollment_verified')
            host.proof=(*host.proof[:3],host.proof[-1][:-1])
            self.assertEqual(deploy.deployment_preflight()['status'],'blocked')
        self.assertFalse(host.messages or host.activated)

    def test_grant_preflight_matches_run_without_normalizing_signed_bytes(self):
        for grant in (' \t ', ' scoped grant '):
            with self.subTest(grant=grant),ExitStack() as stack:
                self.station.grant=grant
                host=enroll(stack,self.home,self.station)
                host.custodian_linked=lambda:True
                stack.enter_context(patch.object(sys,'builtin_module_names',sys.builtin_module_names+(deploy._NAME,)))
                profile=dict(self.profile,authorization_ref=grant)
                if grant.strip():
                    self.assertEqual(deploy.deployment_preflight()['status'],'enrollment_verified')
                    self.assertEqual(prepare(profile).grant,grant)
                    with self.assertRaises(ValueError):prepare(dict(profile,authorization_ref=grant.strip()))
                else:
                    self.assertEqual(deploy.deployment_preflight()['status'],'blocked')
                    with self.assertRaises(ValueError):prepare(profile)
                self.assertFalse(host.messages or host.activated)

    def test_one_live_lease_and_no_transfer(self):
        host=enroll(self.enterContext(ExitStack()),self.home,self.station)
        plan=prepare(self.profile)
        host.account.return_value=self.home/'leases'
        with DeviceLease('synthetic',self.home/'leases') as lease:
            end=time.monotonic()+5
            self.assertIs(plan.station.reserve(lease,end),self.station)
            claim,=host.messages
            self.assertEqual(claim[0],'workbench.protected-session/2')
            directory,lock=os.fstat(lease.dirfd),os.fstat(lease.fd)
            state=(lease.directory/(lease.key+'.state')).stat()
            self.assertEqual(claim[-1],['workbench.held-lease/1',os.getuid(),
                directory.st_dev,directory.st_ino,lock.st_dev,lock.st_ino,
                state.st_dev,state.st_ino,state.st_ctime_ns])
            with self.assertRaisesRegex(ValueError,'already_reserved'):
                plan.station.reserve(lease,end)
            self.assertEqual(len(host.messages),1)
        host.account.return_value=self.home/'other'
        with DeviceLease('synthetic',self.home/'other') as second:
            host.sign=lambda _:host.signature
            with self.assertRaisesRegex(ValueError,'station_binding'):
                prepare(self.profile).station.reserve(second,end)
        self.assertEqual(host.activated,['run'])

    def test_cancel_receipt_scope_and_budget(self):
        for mode in ('confirmed','denied','lost','late'):
            with self.subTest(mode=mode),ExitStack() as stack:
                root=self.home/mode
                root.mkdir()
                host=enroll(stack,root,Station('healthy'))
                plan=prepare(self.profile).station
                lease=stack.enter_context(DeviceLease('synthetic',host.account.return_value))
                end=time.monotonic()+5
                plan.reserve(lease,end)
                entered,resume=threading.Event(),threading.Event()
                def cancel(*args):
                    host.revoked.append(args)
                    entered.set()
                    if not resume.wait(2):raise AssertionError('waiter held lock')
                    if mode=='lost':raise TimeoutError('lost cancellation')
                    return mode!='denied'
                host.revoke_reservation=cancel
                args=lease.key,lease.verification_key
                with ThreadPoolExecutor(1) as pool:
                    limit=time.monotonic()+.15 if mode=='late' else end
                    first=pool.submit(plan.revoke_reservation,*args,limit)
                    try:
                        self.assertTrue(entered.wait(1))
                        start=time.monotonic()
                        self.assertFalse(plan.revoke_reservation(*args,end if mode=='late' else start+.03))
                        self.assertLess(time.monotonic()-start,.8)
                    finally:resume.set()
                    if mode=='lost':
                        with self.assertRaises(TimeoutError):first.result()
                    else:self.assertIs(first.result(),mode=='confirmed')
                self.assertIs(plan.revoke_reservation(*args,end),mode=='confirmed')
                with self.assertRaises(ValueError):plan.revoke_reservation(lease.key,'other',end)
                with self.assertRaises(ValueError):replace(plan,nonce='other').revoke_reservation(*args,end)
                self.assertEqual(host.revoked,[(*args,plan.nonce,limit)])

    def test_join_only_inherits_unsent_local_cleanup(self):
        from workbench.station_runtime import ManagedStation
        for dispatched in (False,True):
            with self.subTest(dispatched=dispatched),ExitStack() as stack:
                root=self.home/str(dispatched)
                root.mkdir()
                host=enroll(stack,root,Station('healthy'))
                station=ManagedStation(host)
                lookup=host.imported.side_effect
                host.imported.side_effect=lambda name: station if name==deploy._NAME else lookup(name)
                plan=prepare(self.profile).station
                lease=stack.enter_context(DeviceLease('synthetic',host.account.return_value))
                end=time.monotonic()+4
                ticket=plan.reserve(lease,end)
                entered,resume=threading.Event(),threading.Event()
                original=host.revoke_reservation if dispatched else ticket.generation.revoke_until
                def pause(*args):
                    entered.set()
                    if not resume.wait(2):raise AssertionError('stuck owner')
                    return original(*args)
                if dispatched:host.revoke_reservation=pause
                else:ticket.generation.revoke_until=pause
                args=lease.key,lease.verification_key
                with ThreadPoolExecutor(2) as pool:
                    first=pool.submit(plan.revoke_reservation,*args,time.monotonic()+.1)
                    try:
                        self.assertTrue(entered.wait(1))
                        join=pool.submit(plan.revoke_reservation,*args,end)
                        if dispatched:
                            self.assertFalse(join.result(timeout=1))
                        else:
                            with self.assertRaises(TimeoutError):join.result(timeout=.2)
                    finally:resume.set()
                    self.assertFalse(first.result())
                    self.assertIs(join.result(),not dispatched)
                self.assertEqual(len(host.revoked),1)

    def test_launcher_custody_one_use_and_revocation(self):
        from workbench.station_runtime import ManagedStation, IssuedTicket
        for mode in ('healthy','stale-image','stale-enrollment','revoked-during-redeem'):
            with self.subTest(mode=mode),ExitStack() as stack:
                station=Station('healthy')
                issuer=enroll(stack,self.home,station)
                runtime=ManagedStation(issuer)
                original=issuer.imported.side_effect
                issuer.imported.side_effect=lambda name: runtime if name==deploy._NAME else original(name)
                plan=prepare(self.profile).station
                issuer.account.return_value=self.home/mode
                lease=stack.enter_context(DeviceLease('synthetic',self.home/mode))
                end=time.monotonic()+5
                if mode.startswith('stale'):
                    if mode=='stale-image':issuer.image.return_value='c'*64
                    else:station.grant='changed'
                    with self.assertRaises(ValueError):plan.reserve(lease,end)
                    self.assertFalse(issuer.messages or issuer.activated)
                    continue
                activate=issuer.activate
                def redeem(body,proof,limit):
                    raw=activate(body,proof,limit)
                    if mode=='revoked-during-redeem':
                        self.assertTrue(plan.revoke_reservation(lease.key,lease.verification_key,end))
                    return raw
                issuer.activate=redeem
                if mode=='healthy':
                    # Test the signed state, not just rejection after consumption.
                    exchange=runtime.activate
                    def check_exchange(body,proof,limit):
                        for args in ((body,b'other',limit),(body,proof,limit+10),(b'other',proof,limit)):
                            with self.assertRaises(ValueError):exchange(*args)
                        self.assertFalse(issuer.activated)
                        return exchange(body,proof,limit)
                    runtime.activate=check_exchange
                    ticket=plan.reserve(lease,end)
                    runtime.activate=exchange
                    self.assertIsInstance(ticket,IssuedTicket)
                    with ticket.generation.sending(end):pass
                    with self.assertRaises(ValueError):
                        runtime.revoke_reservation(lease.key,'other',plan.nonce,end)
                    self.assertEqual(issuer.revoked,[])
                    self.assertTrue(plan.revoke_reservation(lease.key,lease.verification_key,end))
                else:
                    with self.assertRaises(ValueError):plan.reserve(lease,end)
                self.assertEqual(len(issuer.revoked),1)
                with self.assertRaisesRegex(ValueError,'guest_service_changed'):
                    with station.generation.sending(end):self.fail('live after revoke')
                body=deploy._encode(issuer.messages[0])
                for request,proof in ((body,b'other'),(b'other',issuer.signature),(body,issuer.signature)):
                    with self.assertRaises(ValueError):runtime.activate(request,proof,end)
                with self.assertRaises(ValueError):runtime.authorize(body,runtime.deadline)
                self.assertFalse(hasattr(deploy._dispatch,'current'))
                self.assertEqual((len(issuer.messages),issuer.activated),(1,['run']))

    def test_operator_namespace_not_home(self):
        host=enroll(self.enterContext(ExitStack()),self.home,self.station)
        with patch.dict(os.environ,HOME=str(self.home/'other')):
            with patch.object(sys,'builtin_module_names',(*sys.builtin_module_names,deploy._NAME)):
                self.assertEqual(DeviceLease('synthetic').directory,host.account.return_value)
            with DeviceLease('synthetic') as redirected:
                with self.assertRaisesRegex(ValueError,'station_lease_directory'):
                    prepare(self.profile).station.reserve(redirected,time.monotonic()+4)
                self.assertFalse(host.messages)
                self.assertFalse(list(redirected.directory.glob('*.verification.*')))

    def test_lease_replacement_before_activation(self):
        for mode in ('directory','lock','unlock','content','old_body'):
            with self.subTest(mode=mode),ExitStack() as stack:
                root=self.home/mode
                root.mkdir()
                host=enroll(stack,root,self.station)
                lease=stack.enter_context(DeviceLease('synthetic',host.account.return_value))
                sign=host.sign
                def change(body):
                    if mode=='old_body':
                        claim=json.loads(body)
                        return sign(deploy._encode([*deploy._DOMAIN,*claim[7:-1]]))
                    if mode=='unlock':
                        fcntl.flock(lease.fd,fcntl.LOCK_UN)
                    elif mode=='directory':
                        lease.directory.rename(root/'old')
                        lease.directory.mkdir(mode=0o700)
                    elif mode=='lock':
                        path=lease.directory/(lease.key+'.lock')
                        path.rename(root/'old')
                        path.touch(mode=0o600)
                    else:
                        (lease.directory/(lease.key+'.state')).write_bytes(b'{}')
                    return sign(body)
                host.sign=change
                with self.assertRaisesRegex(ValueError,'station_'):
                    prepare(self.profile).station.reserve(lease,time.monotonic()+4)
                self.assertFalse(host.activated)
                if mode=='unlock':
                    with open(lease.directory/(lease.key+'.lock'),'rb') as other:
                        fcntl.flock(other,fcntl.LOCK_EX|fcntl.LOCK_NB)

    def test_changed_active_after_activation_cannot_finish_clean(self):
        with ExitStack() as stack:
            host=enroll(stack,self.home,self.station)
            lease=stack.enter_context(DeviceLease('synthetic',host.account.return_value))
            prepare(self.profile).station.reserve(lease,time.monotonic()+4)
            path=lease.directory/(lease.key+'.state')
            before=path.read_bytes()
            copy=self.home/'changed'
            copy.write_bytes(before)
            copy.chmod(0o600)
            copy.replace(path)
            with self.assertRaisesRegex(ValueError,'station_lease_changed'):
                lease.finish(cleanup_confirmed=True,transport_quarantined=False,server_stopped=True)
            self.assertEqual(path.read_bytes(),before)
            self.assertFalse(lease.finished)

    def test_signature_domain_expiry_and_revocation(self):
        for case in ('guest','expired','revoked','wrong_command'):
            with self.subTest(case=case),ExitStack() as stack:
                host=enroll(stack,self.home,self.station)
                plan=prepare(self.profile)
                host.account.return_value=self.home/case
                lease=stack.enter_context(DeviceLease('synthetic',self.home/case))
                sign=host.sign
                def changed(body):
                    if case=='guest':return sign(b'workbench.local-reader/1')
                    if case=='wrong_command':return sign(body.replace(b'"run"',b'"retest"'))
                    if case=='revoked':lease.release()
                    if case=='expired':time.sleep(.08)
                    return sign(body)
                host.sign=changed
                with self.assertRaises(ValueError):
                    plan.station.reserve(lease,time.monotonic()+(.05 if case=='expired' else 3))
                self.assertFalse(host.activated)

    def test_unchanged_grant_does_not_cover_changed_intent(self):
        host=enroll(self.enterContext(ExitStack()),self.home,self.station)
        first=prepare(self.profile).station
        for change in (dict(_task_digest='c'*64),dict(activity='.Other'),
                       dict(_invocation={'command':'retest'})):
            other=prepare(dict(self.profile,**change)).station
            self.assertNotEqual(first.intent,other.intent)
        self.assertFalse(host.messages)
