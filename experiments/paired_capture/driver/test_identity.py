"""Synthetic Android PM outputs only."""
import unittest
from identity import STOCK, ISOLATED, check_identity


class Identity(unittest.TestCase):
    def test_substring_sibling_and_vendor_prefix(self):
        for name in (STOCK, ISOLATED):
            row = f'PackageName:{name} uid:10501\r\n'
            sibling = f'package:{name}.test uid:10502\r\n'
            for filtered in (row, row+sibling, sibling+row):
                self.assertTrue(check_identity(name, 0, 10501, True, filtered, row))
            self.assertTrue(check_identity(name+'.test', 0, 10502, True, sibling, sibling))

    def test_android_user_is_bound_separately(self):
        row = f'package:{ISOLATED} uid:1010501'
        self.assertTrue(check_identity(ISOLATED, 10, 10501, True, row, row))
        for user, app, installed in [(0, 10501, True), (10, 10502, True),
                                     (10, 10501, False), (10, True, True), (10, 10501, 1)]:
            with self.assertRaises(ValueError):
                check_identity(ISOLATED, user, app, installed, row, row)

    def test_ambiguous_or_shared_results_are_rejected(self):
        row = f'package:{STOCK} uid:10501\n'
        sibling = f'package:{STOCK}.test uid:10502\n'
        for malformed in ('', row+row, sibling, row+'\n', row+sibling+sibling,
                          row+sibling.replace('10502', '10501'), row+sibling.replace('10502','110502'),
                          row+sibling.replace('.test', '.other'), row.replace('10501','+10501'),
                          row.replace('10501','１０５０１'), row+'extra', row.replace('uid:', 'id:')):
            with self.assertRaises(ValueError):
                check_identity(STOCK, 0, 10501, True, malformed, row)
        for query in ('', sibling, row+sibling, row+row):
            with self.assertRaises(ValueError):
                check_identity(STOCK, 0, 10501, True, row, query)
