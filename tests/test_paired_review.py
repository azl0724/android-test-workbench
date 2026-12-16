"""Exercise the independent preview.3 evidence reader with synthetic data only."""
from contextlib import contextmanager
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

import test_operator_flow as flow
from workbench.blind import device
from workbench.blind.common import put, read, sha
from workbench.clone import deepseek, paired
from workbench.clone.port import HOST
from workbench.console import Console


REVIEW = Path(__file__).resolve().parents[1] / 'scripts/review_pair.py'
VERSION = '7c1e36ff6d025e397e2c1ff8ff64003d5d498f87'
OLD_PROBE = 'dev.workbench.fixture.cloneprobe'
OLD_LABEL = 'ATW Probe'


@contextmanager
def historical_operator():
    # These synthetic records exercise the immutable preview.3 readers. The
    # current operator is covered separately by test_operator_flow and the ZIP.
    from workbench.clone import controls, deputy, paired_port, pair_verify, picker_scan, port, queue
    prepare = paired.prepare
    def fixture():
        fields = prepare()
        fields['operator_sha256'] = 'c63beed8b82762b38c446c5a221455d3168fd6dc9241d122afba4bfe7eb5e876'
        return fields
    version = '0.2.0-preview.3'
    # Pin the producer as well as the historical UI. These modules import the
    # identity by value and two selectors bind the label at function definition.
    defaults = (OLD_LABEL, OLD_LABEL + '(1)')
    with (patch.multiple(paired, VERSION=version, prepare=fixture),
          patch.multiple(flow, PROBE=OLD_PROBE, LABEL=OLD_LABEL),
          patch.multiple(controls, PROBE=OLD_PROBE, FIXTURE=OLD_LABEL),
          patch.multiple(port, PROBE=OLD_PROBE, LABEL=OLD_LABEL),
          patch.object(queue, 'PROBE', OLD_PROBE),
          patch.multiple(paired_port, PROBE=OLD_PROBE, LABEL=OLD_LABEL,
                         P=OLD_PROBE + ':id/', DEFAULTS=defaults),
          patch.multiple(pair_verify, VERSION=version, PROBE=OLD_PROBE,
                         LABEL=OLD_LABEL, DEFAULTS=defaults),
          patch.object(picker_scan, 'LABEL', OLD_LABEL),
          patch.dict(picker_scan.choose.__kwdefaults__, target_name=OLD_LABEL),
          patch.dict(paired_port._options.__kwdefaults__, expected=OLD_LABEL),
          patch.object(deputy, 'VERSION', version)):
        yield


def screenshot(stage, frame):
    def chunk(tag, data):
        return (struct.pack('>I', len(data)) + tag + data +
                struct.pack('>I', zlib.crc32(tag + data)))

    rgb = struct.pack('>BH', stage, frame)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 240, 240, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress((b'\x00' + rgb * 240) * 240)) + chunk(b'IEND', b''))


class ReviewTest(unittest.TestCase):
    def audit(self, folder, gate):
        result = subprocess.run([sys.executable, '-I', '-B', '-S', str(REVIEW), str(folder)],
                                capture_output=True, timeout=20, check=False)
        self.assertEqual(result.returncode, 0 if gate == 'ok' else 2, result.stdout)
        self.assertEqual(result.stderr, b'')
        self.assertNotIn(folder.name.encode(), result.stdout)
        self.assertNotIn(b'ATW', result.stdout)
        summary = json.loads(result.stdout)
        self.assertEqual(summary['gate'], gate)
        return summary

    def test_isolated_reader_and_mismatched_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'device.lock').touch()
            apk = root/'clone-probe.apk'
            apk.write_bytes(b'synthetic')
            apk.with_suffix('.apk.sha256').write_text(sha(apk.read_bytes()), encoding='ascii')
            (root/'SOURCE_COMMIT').write_text(VERSION + '\n', encoding='ascii')
            (root/'workbench').mkdir()
            for name in ('console.py', 'console.html', '__main__.py'):
                (root/'workbench'/name).write_bytes((paired.ROOT/'workbench'/name).read_bytes())
            target = dict(package=HOST, app_version='4.1.0', version_code='763',
                          activity=HOST+'/.MainActivity', model='offline', sdk='33')

            def release(phase):
                put(phase/'session.private.json', dict(closed=True, at=device.now()))
                return 'confirmed'

            opinion = dict(focus='L10', diagnosis='需要复查重开前后的进程差异',
                           counterexample='如果进程没有变化，可能读到旧界面',
                           check='对照停止前、重开后的进程记录')
            response = dict(model=deepseek.MODEL, route=deepseek.CLIENT, http_status=None,
                            model_source='client_config', tool_calls=0, client_exit=0,
                            usage=dict(prompt_tokens=10, completion_tokens=5, total_tokens=20),
                            response_sha256='a'*64, content=json.dumps(opinion, ensure_ascii=False))
            with (historical_operator(),
                  patch.multiple(paired, ROOT=root, APK=apk, Phone=flow.SyntheticPhone,
                                 Fixture=flow.SyntheticFixture, release=release,
                                 identify=lambda p: ('synthetic', target),
                                 enrollment=lambda r: (sha(b'synthetic'), target)),
                  patch.object(flow, 'screenshot', screenshot),
                  patch.object(deepseek, 'call', return_value=response) as model,
                  Console(root, deepseek=True) as console):
                key = console.submit(None, consent=True)
                console.worker.join(timeout=30)
                self.assertFalse(console.worker.is_alive())
                model.assert_called_once()
            folder = root/'clone-v1'/key
            summary = self.audit(folder, 'ok')
            self.assertTrue(summary['independent'] and summary['business'] and summary['deputy'])
            self.assertEqual(summary['usage_check'], 'unreconciled')
            for phase in ('first', 'replay'):
                self.assertEqual(summary[phase]['passed'], 11)
            for name, gate in [('frame-00001.xml', 'frames'), ('frame-00002.png', 'frames'),
                               ('first/actions.json', 'artifacts'), ('deputy/request.txt', 'request'),
                               ('deputy/result.txt', 'answer'), ('deputy.json', 'request')]:
                with self.subTest(file=name):
                    path = folder/name
                    original = path.read_bytes()
                    path.write_bytes(b'{}')
                    self.audit(folder, gate)
                    path.write_bytes(original)
            self.assertEqual(read(folder/'task.json')['status'], 'verified')
            self.assertEqual(self.audit(folder, 'ok'), summary)
