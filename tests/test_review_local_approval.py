import unittest
from unittest.mock import patch
from scripts import review_local_approval as review


class DependencyReview(unittest.TestCase):
    def test_only_explicit_offline_mode(self):
        with patch.object(review, 'measure') as measure:
            for args in ([], ['hardware', 'a', 'b'], ['a', 'b'], [review.MODE, 'a']):
                self.assertEqual(review.main(args), 2)
            measure.assert_not_called()

    def test_direct_loads(self):
        def read(*paths):
            return review.linked('candidate:\n' + ''.join(
                '\t' + path + ' (compatibility version 1.0, current version 1.0)\n'
                for path in paths), {'/runtime/Python'})
        python, system = '/runtime/Python', '/usr/lib/libSystem.B.dylib'
        self.assertEqual(read(python, system), [system])
        for paths in [(system,), (python, python, system), (python, system, '@rpath/other'),
                      (python, system, '/usr/lib/../other'), (python, system, '/other/Python')]:
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                read(*paths)

    def test_compare_original_receipts(self):
        import json
        seal = dict(host='h', worker='w', payload='p', generation='g')
        host = 'station-build-seal ' + json.dumps(seal, sort_keys=True)
        owner = 'workbench-custody-owner sha256 o'
        review.compare(seal, 'o', host, owner)
        for field in seal:
            with self.assertRaises(ValueError):
                review.compare({**seal, field: 'changed'}, 'o', host, owner)
        for wrong in ('', owner + '\n' + owner, owner + 'changed'):
            with self.assertRaises(ValueError):
                review.compare(seal, 'o', host, wrong)
