"""Local build inputs only; no credentials, services or device calls."""
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from scripts import bootstrap_local_first as bootstrap
from workbench import deployment_identity as ids, software_boot as sw


class DirectoryFirstTests(unittest.TestCase):
    def test_observer_request_is_bound_and_exclusive(self):
        from workbench import local_operator as op
        from workbench import station_deployment as dep
        binding=('a'*64,'component',op.FIRST_PREFIX+'b'*64)
        items={'issuer.pem':b'issuer role','release.pem':b'release role'}
        with tempfile.TemporaryDirectory() as d, \
             patch.object(op,'source',return_value=binding), \
             patch.object(bootstrap,'material',return_value=(b'original',items,b'')):
            root=Path(d).resolve()
            op._publish(root/'material.json',b'different')
            with self.assertRaises(ValueError):bootstrap.observer_request((),root)
            request=root/'observer-scope.request'
            self.assertFalse(request.exists())
            (root/'material.json').write_bytes(b'original')
            bootstrap.observer_request((),root)
            fields=[dep._sha(items['issuer.pem']),binding[0],binding[2]]
            expected=['workbench.observer-build/1',dep._sha(items['release.pem']),
                      dep._sha(dep._encode([*dep._DOMAIN,*fields])),*fields]
            self.assertEqual(request.read_bytes(),dep._encode(expected))
            with self.assertRaises(FileExistsError):bootstrap.observer_request((),root)
            self.assertFalse((root/'observer-scope.sig').exists())

    def test_distinct_roles_and_exact_order(self):
        points={name:b'\x04'+bytes([index])*64 for index,name in
                enumerate(('release','issuer','current','approval'),1)}
        # Structural bytes, not elliptic curve keys. No real enrollment.
        with patch.object(bootstrap.dep,'_key_identity',lambda data,end:sw.digest(data).hex()):
            items,prints=bootstrap.public_inputs(points)
            self.assertEqual(len(set(prints.values())),4)
            self.assertEqual(items['local-v2.points'],points['current']+points['approval'])
            self.assertEqual(items['station.tag'],sw.digest(b'workbench.directory-issuer/1'+points['issuer']))
            self.assertEqual(items['issuer.pem'],sw.pem(points['issuer']))
            for invalid in (dict(points,approval=points['current']),dict(points,issuer=b''),{}):
                with self.assertRaises(ValueError):bootstrap.public_inputs(invalid)

    def test_signature_modes_are_disjoint(self):
        with tempfile.TemporaryDirectory() as d:
            image=Path(d)/'workbench-host'
            image.write_bytes(b'fixture')
            def run(args,**kwargs):
                calls.append(args)
                return subprocess.CompletedProcess(args,0,stdout=(
                    'CDHash='+'a'*40+'\nIdentifier='+role+'\n'+detail+'\n').encode(),stderr=b'')
            with patch.object(ids.subprocess,'run',run),patch.object(ids.os,'getuid',return_value=502), \
                 patch.object(ids.os,'geteuid',return_value=502),patch.object(Path,'lstat') as stat:
                stat.return_value.st_uid=502
                for dev,detail,role,ok in [
                    (True,'Signature=adhoc','org.workbench.first.host',True),
                    (True,'Signature=adhoc','org.workbench.first.owner',False),
                    (False,'Signature=adhoc','org.workbench.first.host',False),
                    (False,'Authority=Example','other',True),
                    (True,'Authority=Example','org.workbench.first.host',False)]:
                    calls=[]
                    if ok:ids.image(image,time.monotonic()+1,development=dev)
                    else:
                        with self.assertRaises(ValueError):
                            ids.image(image,time.monotonic()+1,development=dev)
                    self.assertEqual(len(calls),2)
                    self.assertEqual(calls[0][-2],'-R=identifier "org.workbench.first.host"'
                                     if dev else '-R=anchor apple generic')

    def test_no_first_policy_from_cli_or_unrelated_grant(self):
        policy=('a','b')
        self.assertNotIn(policy,ids._FIRST_DEV)
        with patch.object(ids,'_FIRST_DEV',frozenset([policy])):
            with self.assertRaises(ValueError):
                sw.manifest({'grant':'other'},policy,(),time.monotonic()+1)
        self.assertNotIn(policy,ids._FIRST_DEV)
