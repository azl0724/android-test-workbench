import hashlib
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_task_compare import event, pair, trace
from workbench.task_compare import compare
from workbench.task_report import execute_task_compare, read_trace, write_task_report


class TaskReportTests(unittest.TestCase):
    def test_cto_structural_vector_and_start_mismatch(self):
        old_steps = [('open_profile', 'tap'), ('open_edit', 'tap'),
                     ('set_name', 'input'), ('save', 'tap'), ('confirm_save', 'confirm')]
        new_steps = old_steps[:3] + [('repeat_name', 'input'), ('save', 'tap'),
                    ('repeat_popup', 'popup_dismiss'), ('additional_confirm', 'confirm'), old_steps[-1]]
        traces = []
        for steps, retries in ((old_steps, 1), (new_steps, 3)):
            events = [event(str(i), op, target) for i, (target, op) in enumerate(steps)]
            events += [event('retry' + str(i), 'retry', 'lookup', 'retry') for i in range(retries)]
            traces.append(trace(events))
        result = compare(*traces)
        self.assertEqual((result['baseline']['user_actions'], result['current']['user_actions'],
                          result['user_action_delta']), (5, 8, 3))
        self.assertEqual([p for c in result['changes'] for p in c['current_positions']], [4, 6, 7])
        self.assertEqual([result[k]['categories']['retry'] for k in ('baseline', 'current')], [1, 3])
        # Different target names are not evidence of the same logical field.
        self.assertEqual(result['current']['repeated_interactions'], [])
        traces[1]['start'] = 'different'
        result = compare(*traces)
        self.assertEqual(result['reasons'], ['start_mismatch'])
        self.assertEqual(result['exit_code'], 2)
        self.assertNotIn('user_action_delta', result)

    def test_invalid_bytes_duplicate_keys_and_resource_bound(self):
        samples = [b'{"x":1,"x":2}', b'{"x":NaN}', b'\xff',
                   b'[' * 2000 + b']' * 2000, b' ' * (2 * 1024 * 1024 + 1)]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'trace.json'
            for raw in samples:
                with self.subTest(size=len(raw)):
                    path.write_bytes(raw)
                    with self.assertRaises(ValueError):
                        read_trace(path)

    def test_hashes_bind_original_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            paths = [root / 'a.json', root / 'b.json']
            for path, data in zip(paths, pair()):
                path.write_bytes(json.dumps(data, indent=3).encode())
            before = [p.read_bytes() for p in paths]
            code, _ = execute_task_compare(SimpleNamespace(baseline=paths[0], current=paths[1], output=root/'out'))
            self.assertEqual(code, 0)
            result = json.loads((root/'out/task-comparison.json').read_text())
            self.assertEqual(result['input_sha256'], dict(zip(('baseline', 'current'),
                             [hashlib.sha256(raw).hexdigest() for raw in before])))
            self.assertEqual([p.read_bytes() for p in paths], before)

    def test_occupied_and_symlink_outputs_preserved(self):
        old, new = pair()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            occupied = root/'occupied'; occupied.mkdir()
            (occupied/'keep').write_bytes(b'original')
            link = root/'link'; link.symlink_to(occupied, target_is_directory=True)
            for folder in (occupied, link):
                with self.assertRaises(ValueError):
                    write_task_report(folder, compare(old, new), old, new)
            self.assertEqual((occupied/'keep').read_bytes(), b'original')
            self.assertEqual(list(occupied.iterdir()), [occupied/'keep'])

    def test_partial_publication_failure_rolls_back(self):
        old, new = pair()
        real_link = os.link
        calls = []
        def fail_second(source, destination):
            calls.append(destination)
            if len(calls) == 2:
                raise OSError('synthetic publication failure')
            real_link(source, destination)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()/'out'
            with patch('workbench.task_report.os.link', side_effect=fail_second):
                with self.assertRaisesRegex(OSError, 'synthetic'):
                    write_task_report(folder, compare(old, new), old, new)
            self.assertEqual(len(calls), 2)
            self.assertEqual(list(folder.iterdir()), [])

    def test_whitespace_identity_is_not_comparable_evidence(self):
        for key in ('task', 'package', 'start', 'data', 'completion', 'version'):
            old, new = pair(); new[key] = '  '
            with self.subTest(key=key), self.assertRaises(ValueError):
                compare(old, new)
