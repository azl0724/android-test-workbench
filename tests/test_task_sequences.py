import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from test_task_compare import event, trace
from workbench.task_compare import metrics
from workbench.task_sequences import repeated_sequences


def sequence(targets):
    return [event(str(n), 'tap', t) for n, t in enumerate(targets)]


class TaskSequencesTests(unittest.TestCase):
    def test_shortest_unit_maximal_run_and_nonoverlapping_positions(self):
        rows = repeated_sequences(sequence('ABABABCC'))
        self.assertEqual([(x['period'], x['repetitions']) for x in rows], [(2, 3), (1, 2)])
        self.assertEqual(rows[0]['user_event_positions'], [1, 2, 3, 4, 5, 6])
        self.assertEqual(rows[1]['dispatch_ids'], ['6', '7'])

    def test_unknown_actions_observations_and_recovery_are_barriers(self):
        for category, status in [('user_action', 'execution_unknown'), ('observation', 'execution_unknown'),
                                 ('recovery', 'completed'), ('retry', 'completed')]:
            with self.subTest(category=category):
                rows = sequence('ABAB')
                barrier = event('barrier', 'other', 'fixture', category)
                barrier['status'] = status
                rows.insert(2, barrier)
                self.assertEqual(repeated_sequences(rows), [])

    def test_completed_observation_does_not_become_user_step(self):
        rows = sequence('ABAB')
        rows.insert(2, event('observe', 'observe', 'fixture', 'observation'))
        result = metrics(trace(rows))
        self.assertEqual(result['user_actions'], 4)
        self.assertEqual(result['repeated_action_sequences'][0]['user_event_positions'], [1, 2, 3, 4])

    def test_values_and_operations_are_part_of_identity(self):
        rows = sequence('ABAB'); rows[3]['value_digest'] = 'different'
        self.assertEqual(repeated_sequences(rows), [])
        rows = sequence('ABAB'); rows[3]['operation'] = 'input'
        self.assertEqual(repeated_sequences(rows), [])
        self.assertEqual(repeated_sequences(sequence([str(i) for i in range(1000)])), [])

    def test_real_compare_cli_produces_candidates_without_quality_verdict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for name, data in [('old', trace(sequence('AB'))), ('new', trace(sequence('ABAB'), 'new'))]:
                (root/(name+'.json')).write_text(json.dumps(data))
            proc = subprocess.run([sys.executable, '-m', 'workbench', 'compare-task',
                '--baseline', str(root/'old.json'), '--current', str(root/'new.json'), '--output', str(root/'out')],
                capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            result = json.loads((root/'out/task-comparison.json').read_text())
            self.assertEqual(result['current']['repeated_action_sequences'][0]['repetitions'], 2)
            self.assertEqual(result['user_action_delta'], 2)
            self.assertIn('不是页面循环证明', (root/'out/task-comparison.html').read_text())
