"""No issuer fixture, keys, signing or Android calls."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.build_observer_apk import checked_build
from scripts.observer_issuer import _envelope


class IssuerInputTests(unittest.TestCase):
    def test_unenrolled_stops_before_read_or_build(self):
        with TemporaryDirectory() as folder:
            out = Path(folder)/'out'
            with self.assertRaisesRegex(ValueError, 'observer_release_policy_missing'):
                checked_build(out, None, approved_station=Path(folder)/'absent')
            self.assertFalse(out.exists())

    def test_exact_framing_only_not_approval(self):
        header = b'WBREL001'+bytes([0,1,0,2])+b'a'*64+b'b'*64
        data = header+b'xyz'
        self.assertEqual(_envelope(data), (b'x','a'*64,'b'*64,b'yz'))
        for invalid in (data[:-1], data+b'!', data.upper(), b'', data[1:]):
            with self.assertRaises(ValueError):
                _envelope(invalid)
