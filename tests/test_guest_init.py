import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench.cli import execute, parser
from workbench.reader_config import PACKAGE, load


class InitTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.src=self.root/'serial';self.dest=self.root/'read.json'
        self.src.write_text('synthetic-device\n');self.src.chmod(0o600)

    def init(self):
        p=subprocess.run([sys.executable,'-m','workbench','init-guest-read','--serial-file',str(self.src),
                          '--sdk',str(self.root),'--output',str(self.dest)],capture_output=True,text=True)
        self.assertNotIn('synthetic-device',p.stderr+p.stdout)
        self.assertNotIn(str(self.root),p.stderr+p.stdout)
        return p.returncode

    def test_init_private_no_clobber_and_no_fake_business_fields(self):
        self.assertEqual(self.init(),0)
        raw=self.dest.read_bytes();self.assertEqual(self.dest.stat().st_mode&0o777,0o600)
        self.assertEqual(load(self.dest,PACKAGE)[0]['serial'],'synthetic-device')
        self.assertTrue({'home_anchor','agreements','permissions','navigation'}.isdisjoint(json.loads(raw)))
        self.assertEqual(self.init(),2);self.assertEqual(self.dest.read_bytes(),raw)

    def test_bad_sources(self):
        self.src.chmod(0o644);self.assertEqual(self.init(),2);self.src.chmod(0o600)
        for invalid in ('*','one\ntwo','tcp://arbitrary','{"trusted":true}'):
            self.src.write_text(invalid);self.assertEqual(self.init(),2)
        self.assertFalse(self.dest.exists())

    def test_public_ref_does_not_authorize_either_locally_issued_selector(self):
        archive=self.root/'baseline'
        archive.write_text(json.dumps(dict(schema=1,package=PACKAGE,issues=[dict(id='i',kind='app_error')])))
        for serial in ('fixture-A','fixture-B'):
            self.src.write_text(serial);self.assertEqual(self.init(),0)
            for mode in ('run','retest'):
                args=parser().parse_args([mode,*(['--package',PACKAGE] if mode=='run' else
                    ['--report',str(archive),'--issue','i']),'--guest-read-preflight',
                    '--guest-read-config',str(self.dest),'--output',str(self.root/'out')])
                with patch('workbench.mac_guest_preflight.read_preflight') as read:
                    code,folder=execute(args)
                self.assertEqual(code,2);read.assert_not_called()
                self.assertEqual(json.loads((folder/'report.json').read_text())['errors'],
                                 ['guest_original_resource_authority_unavailable'])
                args.guest_qtscrcpy_peer=True
                with patch('workbench.mac_guest_preflight.read_preflight') as read:
                    code,folder=execute(args);read.assert_not_called()
                self.assertEqual(code,2)
                self.assertEqual(json.loads((folder/'report.json').read_text())['errors'],
                                 ['guest_original_resource_authority_unavailable'])
            self.dest.unlink()

    def test_no_mixing_escalation_or_wrong_target(self):
        self.assertEqual(self.init(),0)
        raw=json.loads(self.dest.read_bytes())
        for package,options,edit in [
                (PACKAGE,[],{}),('com.example.other',['--guest-read-preflight'],{}),
                (PACKAGE,['--guest-read-preflight','--serial','alternate'],{}),
                (PACKAGE,['--guest-read-preflight','--device-profile','other'],{}),
                (PACKAGE,['--guest-read-preflight'],{'permissions':['grant']}),
                (PACKAGE,['--guest-read-preflight'],{'serial':False}),
                (PACKAGE,['--guest-read-preflight'],{'authorization':'other'})]:
            self.dest.write_text(json.dumps(dict(raw,**edit)))
            args=parser().parse_args(['run','--package',package,'--output',str(self.root/'out'),
                                      '--guest-read-config',str(self.dest),*options])
            with patch('workbench.mac_guest_preflight.read_preflight') as reader:
                code,folder=execute(args);self.assertEqual(code,2);reader.assert_not_called()
            self.assertNotIn('synthetic-device',(folder/'report.json').read_text())
