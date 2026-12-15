import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from workbench.component_journal import interpret


class ReceiptBytes(unittest.TestCase):
    def child(self,encoding,mode):
        root=Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as d:
            env=dict(os.environ,HOME=d,PYTHONIOENCODING=encoding,PYTHONPATH=str(root),
                     PYTHONDONTWRITEBYTECODE='1')
            proc=subprocess.run([sys.executable,str(root/'tests/component_receipt_child.py'),mode],
                                cwd=root,env=env,capture_output=True,timeout=10)
            self.assertEqual(proc.returncode,2,proc.stderr)
            self.assertEqual(int((Path(d)/'count').read_text()),int(not mode.startswith('zero')))
            audit,=Path(d).rglob('*.reconcile.*')
            data=audit.read_bytes()
            return data,proc.stdout,proc.stderr.decode(encoding)

    def test_os_captured_bytes_across_text_encodings(self):
        for encoding in ('utf-8','utf-8-sig','utf-16'):
            for mode in ('healthy','zero'):
                with self.subTest(encoding=encoding,mode=mode):
                    raw,wire,summary=self.child(encoding,mode)
                    self.assertEqual(wire,json.dumps(json.loads(wire),ensure_ascii=True,
                                     separators=(',',':'),sort_keys=True).encode('ascii')+b'\n')
                    outcome=interpret(raw,wire)
                    if mode=='healthy':
                        self.assertIn('launcher_component_observed',summary)
                        self.assertEqual(outcome['fields'],{'launcher_component':'com.pengyou.cloneapp/.Fixture'})
                    else:
                        self.assertIn(outcome['reason'],summary)
                        self.assertEqual(outcome['send_phase'],'not_sent')
                        self.assertNotIn('component',json.loads(wire))

    def test_read_decode_failure_never_releases_an_opening(self):
        for fault in ('read_error','short_read','bad_decode'):
            for mode in ('healthy','zero'):
                with self.subTest(fault=fault,mode=mode):
                    raw,wire,summary=self.child('utf-16',mode+'_'+fault)
                    receipt=json.loads(wire)
                    self.assertNotIn('component',receipt);self.assertNotIn('nonce',receipt)
                    outcome=interpret(raw,wire)
                    self.assertEqual(receipt['failure'],outcome)
                    self.assertEqual(outcome['send_phase'],'not_sent' if mode=='zero' else 'committed_unconfirmed')
                    self.assertIn(outcome['reason'],summary)

    def test_output_failure_no_accepted_receipt_no_retry(self):
        for fault in ('short_write','broken_pipe','flush_error'):
            for mode in ('healthy','zero'):
                with self.subTest(fault=fault,mode=mode):
                    raw,wire,summary=self.child('utf-8-sig',mode+'_'+fault)
                    phase='not_sent' if mode=='zero' else 'committed_unconfirmed'
                    self.assertIn('component_receipt_delivery_unknown; send_phase='+phase,summary)
                    self.assertNotIn('launcher_component_observed',summary)
                    self.assertFalse(wire.endswith(b'\n'))
                    self.assertEqual(interpret(raw,wire)['send_phase'],phase)
                    self.assertNotIn('fields',interpret(raw,wire))
