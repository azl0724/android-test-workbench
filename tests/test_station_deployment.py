"""Ephemeral synthetic authority only. Never installs a key or a provider."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import tempfile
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
        assert claim[:7]==list(deploy._DOMAIN) and claim[8]==self.station.resource
        assert claim[9]==self.station.grant and claim[12]==os.getpid()
        self.activated.append(claim[10])
        self.station.key=claim[13]
        self.station.events.append('reserve')
        return self.station

    def revoke_reservation(self,resource,key,nonce,end):
        self.revoked.append((resource,key,nonce))
        return True


def enroll(stack,home,station):
    host=Host(home,station)
    image='a'*64
    pin=deploy._sha(deploy._encode([*deploy._DOMAIN,image,deploy._sha(host.public),
                                    station.resource,station.grant]))
    stack.enter_context(patch.object(deploy,'_launcher',return_value=(image,host)))
    stack.enter_context(patch.object(deploy,'_ENROLLMENTS',frozenset([(image,pin)])))
    return host


@unittest.skipUnless(Path('/usr/bin/openssl').is_file(),'host signature verifier')
class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.station=Station('healthy')
        self.profile=dict(serial='synthetic',package='com.pengyou.cloneapp',data_scope='read_only',
                          schema='android-ui-device/1',authorization_ref=self.station.grant,
                          _invocation={'command':'run'},_task_digest='b'*64)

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

    def test_one_live_lease_and_no_transfer(self):
        host=enroll(self.enterContext(ExitStack()),self.home,self.station)
        plan=prepare(self.profile)
        with DeviceLease('synthetic',self.home/'leases') as lease:
            end=time.monotonic()+5
            self.assertIs(plan.station.reserve(lease,end),self.station)
            with self.assertRaisesRegex(ValueError,'already_reserved'):
                plan.station.reserve(lease,end)
            self.assertEqual(len(host.messages),1)
        with DeviceLease('synthetic',self.home/'other') as second:
            host.sign=lambda _:host.signature
            with self.assertRaisesRegex(ValueError,'station_binding'):
                prepare(self.profile).station.reserve(second,end)
        self.assertEqual(host.activated,['run'])

    def test_signature_domain_expiry_and_revocation(self):
        for case in ('guest','expired','revoked','wrong_command'):
            with self.subTest(case=case),ExitStack() as stack:
                host=enroll(stack,self.home,self.station)
                plan=prepare(self.profile)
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
