"""Only synthetic mutations of the portable, redacted matrix."""
import copy
import unittest

from workbench.clone.report import CONTRACT
from workbench.experience.summary import attempt_matrix


class AttemptMatrixTests(unittest.TestCase):
    def setUp(self):
        self.data = copy.deepcopy(CONTRACT["portable_review"])
        self.attempts = self.data["attempts"]

    def test_reject_bad_ordinal_or_incomplete_pass(self):
        for pair in ([9, 1], [1, 1], [1, 53], [True, 4], [0, 3], [4]):
            self.attempts[0]["frames"][0] = pair
            with self.assertRaises(RuntimeError):
                attempt_matrix(self.data)

    def test_no_erasing_blocked_attempt(self):
        self.attempts[1]['exit'] = 0
        with self.assertRaises(RuntimeError):
            attempt_matrix(self.data)

    def test_no_combining_partial_attempts(self):
        del self.attempts[3:]
        self.data['compared'][1] = self.attempts[2]['label']
        self.data['steps']['L03'][0] = 'verified'
        with self.assertRaises(RuntimeError):
            attempt_matrix(self.data)

    def complete(self):
        del self.attempts[3:]
        synthetic = copy.deepcopy(self.attempts[0])
        synthetic['label'] = '合成复测'
        self.attempts.append(synthetic)
        self.data['compared'][1] = synthetic['label']
        self.data['pair_check']['different_written_values'] = True
        for row in self.data['steps'].values():
            row[0] = 'verified'
        attempt_matrix(self.data)
        return synthetic

    def test_no_unverified_pair(self):
        self.complete()
        for key in self.data['pair_check']:
            with self.subTest(key=key):
                self.data['pair_check'][key] = False
                with self.assertRaises(RuntimeError):
                    attempt_matrix(self.data)
                self.data['pair_check'][key] = True

    def test_blocked_history_cannot_be_overwritten(self):
        self.complete()
        self.attempts[2]['frames'].append([12,16])
        with self.assertRaises(RuntimeError):
            attempt_matrix(self.data)
        del self.attempts[2]
        with self.assertRaises(RuntimeError):
            attempt_matrix(self.data)

    def test_reused_or_reversed_evidence(self):
        for first, second in [(8, 9), (6, 9)]:
            frames = self.complete()['frames']
            frames[first], frames[second] = frames[second], frames[first]
            with self.assertRaises(RuntimeError):
                attempt_matrix(self.data)
        frames = self.complete()['frames']
        frames[9] = frames[8]
        with self.assertRaises(RuntimeError):
            attempt_matrix(self.data)
        self.complete()['frames'] = [[1,2]] * 11
        with self.assertRaises(RuntimeError):
            attempt_matrix(self.data)

    def test_cannot_skip_write_or_compare_unrelated_runs(self):
        self.complete()
        self.data['steps']['L07'][0] = 'blocked'
        with self.assertRaises(RuntimeError):
            attempt_matrix(self.data)
        self.complete()
        self.data['compared'][1] = self.attempts[1]['label']
        with self.assertRaises(RuntimeError):
            attempt_matrix(self.data)
