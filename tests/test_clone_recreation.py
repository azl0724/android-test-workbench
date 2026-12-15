"""Synthetic local captures only. No evidence of uninstall or deletion actions."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from test_clone_counterexamples import png
from test_clone_port import PROBE, widget
from workbench.clone import recheck


class Recreation(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.paths = [Path(folder.name) / f'private-{i}.xml' for i in range(4)]
        self.token = 'ATW' + 'e' * 16
        self.other = 'ATW' + 'f' * 16
        for i, path in enumerate(self.paths):
            self.capture(i, 'EMPTY' if i == 2 else self.token)
            path.with_suffix('.png').write_bytes(png(i))

    def capture(self, i, marker):
        root = ET.Element('hierarchy')
        body = widget(root, 'body', cls='LinearLayout', pkg=PROBE)
        widget(body, 'process_id', 'abcd'[i] * 32, pkg=PROBE)
        widget(body, 'marker', marker, pkg=PROBE)
        widget(body, 'status', 'SAVED' if i == 0 else 'READY', pkg=PROBE)
        widget(body, 'input', marker if i == 0 else '', 'EditText', pkg=PROBE)
        widget(body, 'save', 'Save', 'Button', pkg=PROBE, enabled=marker == 'EMPTY')
        self.paths[i].write_bytes(ET.tostring(root))

    def verify(self, code, paths=None):
        out = StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            result = recheck.main(['recreation', *map(str, self.paths if paths is None else paths)])
        self.assertEqual(result, code)
        data = json.loads(out.getvalue())
        self.assertTrue(all(type(v) is bool for v in data.values()))
        self.assertEqual(data, dict(comparison_complete=code != 2, old_marker_reappeared=code == 1,
                                    new_clone_empty=code == 0, deletion_proven=False,
                                    reinstall_proven=False))

    def test_old_value_reappears(self):
        self.verify(1)

    def test_empty_new_clone(self):
        self.capture(3, 'EMPTY')
        self.verify(0)

    def test_unattributable_values(self):
        for i, value in [(0, 'EMPTY'), (1, 'EMPTY'), (1, self.other), (2, self.token),
                         (3, self.other), (3, 'invalid')]:
            with self.subTest(stage=i):
                self.capture(i, value)
                self.verify(2)
                self.capture(i, 'EMPTY' if i == 2 else self.token)

    def test_invalid_fields_and_reused_process(self):
        for i, field, key, value in [(0, 2, 'text', 'READY'), (0, 3, 'text', self.other),
                                     (1, 0, 'text', 'a'*32), (2, 0, 'text', 'b'*32),
                                     (3, 0, 'text', 'c'*32), (3, 1, 'displayed', 'false'),
                                     (3, 2, 'text', 'SAVED'), (3, 4, 'enabled', 'true'),
                                     (2, 1, 'package', 'external')]:
            with self.subTest(stage=i, field=field):
                path = self.paths[i]
                original = path.read_bytes()
                tree = ET.fromstring(original)
                tree[0][field].set(key, value)
                path.write_bytes(ET.tostring(tree))
                self.verify(2)
                path.write_bytes(original)

    def test_image_reuse_broken_pairs_and_missing_args(self):
        self.verify(2, [])
        self.verify(2, self.paths[:3])
        self.verify(2, [*self.paths[:3], self.paths[1]])
        path = self.paths[3].with_suffix('.png')
        path.write_bytes(self.paths[1].with_suffix('.png').read_bytes())
        self.verify(2)
        path.write_bytes(png(3)[:-4])
        self.verify(2)
        path.unlink()
        self.verify(2)
        path.hardlink_to(self.paths[1].with_suffix('.png'))
        self.verify(2)

    def test_malformed_xml_or_ambiguous_marker(self):
        path = self.paths[3]
        root = ET.fromstring(path.read_bytes())
        widget(root, 'marker', 'EMPTY', pkg=PROBE)
        path.write_bytes(ET.tostring(root))
        self.verify(2)
        path.write_bytes(b'<hierarchy')
        self.verify(2)
