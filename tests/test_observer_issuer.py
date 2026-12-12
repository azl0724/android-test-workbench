"""Public encoding checks only. No enrollment, signing or Android calls."""
import shutil
import time
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.build_observer_apk import checked_build
from scripts.observer_issuer import _compatible, _envelope


class IssuerInputTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'requires JDK')
    def test_shared_observer_key_contract(self):
        # Curve generator and artificial modulus, never used as trust material.
        ec = bytes.fromhex('3059301306072a8648ce3d020106082a8648ce3d03010703420004'
                           '6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296'
                           '4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5')
        rsa = (bytes.fromhex('30820122300d06092a864886f70d01010105000382010f003082010a0282010100')
               + ((1 << 2048)-159).to_bytes(256,'big') + bytes.fromhex('0203010001'))
        ed = bytes.fromhex('302a300506032b6570032100') + ((4*pow(5,-1,2**255-19))%(2**255-19)).to_bytes(32,'little')
        for data in (rsa, ec):
            _compatible(data, time.monotonic()+10)
        for data in (ed, ec+b'!', rsa[:-1]):
            with self.assertRaisesRegex(ValueError,'observer_issuer_unverified'):
                _compatible(data, time.monotonic()+10)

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
