"""Protocol-only tests. Never run adb or install a real package."""
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from workbench.blind.common import canonical
from workbench.clone.fixture import Fixture, installation_sha256, matches_installation, package_identity
from workbench.clone.lifecycle import Blocked
from workbench.clone.port import HOST, PROBE


APK = b'offline test bytes'
DIGEST = sha256(APK).hexdigest()


def dump(pkg, app):
    return (f'Packages:\n  Package [{pkg}] (ab):\n    appId={app}\n'
            '    versionName=1.0\n    versionCode=1 minSdk=26\n'
            '    User 0: installed=true hidden=false\n'
            '      firstInstallTime=2026-01-01 00:00:00\n    User 12: installed=false')


class FixtureTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.apk = Path(folder.name) / 'probe.apk'
        self.apk.write_bytes(APK)
        self.phone = SimpleNamespace(serial='private-serial', guard=lambda: None)
        self.fixture = Fixture(self.phone, self.apk, DIGEST)
        self.now = '2026-01-01T00:00:00'
        self.stamp = '2026-01-01 00:00:00'
        self.user = '0'
        self.listing = 'PackageName:' + HOST + ' uid:23456'
        self.installed = False
        self.uid = 10123
        self.location = '/data/app/~~random==/' + PROBE + '-more==/base.apk'
        self.digest = DIGEST
        self.writes = []
        self.lost = None
        self.keep = False
        mock = patch('workbench.clone.fixture.subprocess.run', side_effect=self.run_command)
        mock.start()
        self.addCleanup(mock.stop)

    def run_command(self, argv, *, input, capture_output, timeout, check):
        self.assertEqual(argv[1:5], ['-s', 'private-serial', 'shell', '-T'])
        self.assertTrue(check and capture_output and timeout > 0)
        command = ' '.join(argv[5:])
        if command == 'am get-current-user':
            reply = self.user
        elif command == 'date +%Y-%m-%dT%H:%M:%S':
            reply = self.now
        elif command.startswith('cmd package resolve-activity --brief --user 0 ') and argv[-1] == PROBE:
            reply = PROBE+'/.MainActivity'
        elif command == 'pm list packages -u --user 0 ' + PROBE:
            reply = 'package:' + PROBE if self.installed else ''
        elif command == 'pm list packages -U --user 0 ' + HOST:
            reply = self.listing
        elif command == 'pm list packages -U --user 0 ' + PROBE:
            reply = f'package:{PROBE} uid:{self.uid}' if self.installed else ''
        elif command in ('dumpsys package '+HOST, 'dumpsys package '+PROBE):
            pkg = argv[-1]
            reply = dump(pkg, self.uid if pkg == PROBE else 23456)
            if pkg == PROBE:
                reply = reply.replace('2026-01-01 00:00:00', self.stamp)
            if pkg == PROBE and not self.installed:
                reply = 'Unable to find package: '+PROBE
        elif command == 'pm path --user 0 ' + PROBE:
            reply = 'package:' + self.location
        elif command == 'sha256sum ' + self.location:
            reply = self.digest + '  ' + self.location
        else:
            if command == f'pm install -R --user 0 -S {len(APK)}':
                self.assertFalse(self.installed)
                self.assertEqual(input, APK)
                self.installed = True
                self.writes.append('install')
            elif command == 'pm uninstall --user 0 --versionCode 1 ' + PROBE:
                self.assertTrue(self.installed)
                self.installed = self.keep
                self.writes.append('remove')
            else:
                self.fail(command)
            if self.lost == self.writes[-1]:
                raise subprocess.TimeoutExpired(argv, timeout)
            reply = 'Success'
        return subprocess.CompletedProcess(argv, 0, (reply + '\n').encode(), b'')

    def test_dual_source(self):
        listing = f'PackageName:{PROBE} uid:23456'
        good = dump(PROBE, 23456)
        self.assertEqual(package_identity(PROBE, '0', listing, good)[0], 23456)
        secondary = good.replace('User 0:', 'User 10:')
        self.assertEqual(package_identity(PROBE, '10', listing.replace('23456','1023456'),
                                          secondary)[0], 1023456)
        for bad in (good+ '\n    User 12: installed=false', good+ '\n'+good,
                    good.replace('false','true'), good.replace('true','false'),
                    good.replace('false','?'), good.replace('installed=false',''),
                    good.replace('false','false installed=true'), good.replace(PROBE, HOST),
                    good.replace('23456','23457'), good.replace('versionCode=1','versionCode=2')):
            self.assertRaises(Blocked, package_identity, PROBE, '0', listing, bad)
        for bad in (listing+'\n'+listing, listing.replace(PROBE,PROBE+'.extra'),
                    listing.replace('23456','123456'), listing.replace('PackageName','other')):
            self.assertRaises(Blocked, package_identity, PROBE, '0', bad, good)

    def test_stale_install_generation(self):
        self.now = '2026-01-02T00:00:00'
        self.assertRaises(Blocked, self.fixture.install)
        self.assertNotIn('installation_sha256', self.fixture.receipt)
        self.assertTrue(self.fixture.uncertain)
        self.assertRaises(Blocked, self.fixture.remove)
        self.assertEqual(self.writes, ['install'])

    def test_user_switch(self):
        self.fixture.install()
        self.user = '12'
        self.assertRaises(Blocked, self.fixture.remove)
        self.assertEqual(self.writes, ['install'])

    def test_complete_once(self):
        f = self.fixture
        f.absent()
        f.install()
        self.assertTrue(f.owned)
        f.check()
        f.remove()
        self.assertFalse(f.owned or f.uncertain)
        fields = dict(package=PROBE, apk_sha256=DIGEST, user='0', host_uid=23456, uid=10123,
                      path=self.location, firstInstallTime=self.stamp)
        self.assertEqual(f.receipt, dict(installation_sha256=sha256(canonical(fields)).hexdigest(),
                                         sha256=DIGEST, host_uid=23456, uid=10123, uid_verified=True, absent_before=True,
                                         installed=True, removed=True, absent_after=True))
        for action in (f.install, f.remove):
            self.assertRaises(Blocked, action)
        self.assertEqual(self.writes, ['install', 'remove'])

    def test_generation_bound_to_exact_observation(self):
        f = self.fixture
        f.install()
        stamp = datetime.fromisoformat(self.stamp)
        fields = dict(apk_sha256=DIGEST, user='0', host_uid=23456, uid=self.uid,
                      path=self.location, stamp=stamp)
        self.assertTrue(matches_installation(f.receipt, **fields))
        for change in (dict(apk_sha256='0'*64), dict(host_uid=23457), dict(uid=self.uid+1),
                       dict(path=self.location.replace('random', 'another')),
                       dict(stamp=stamp+timedelta(seconds=1))):
            other = dict(fields, **change)
            self.assertNotEqual(installation_sha256(**other), f.receipt['installation_sha256'])
            self.assertFalse(matches_installation(f.receipt, **other))
        for change in (dict(user='1'), dict(uid=True), dict(path=''), dict(stamp=None),
                       dict(stamp=stamp.replace(microsecond=1))):
            self.assertFalse(matches_installation(f.receipt, **dict(fields, **change)))
        for change in (dict(installed=1), dict(uid_verified=False), dict(absent_before=False),
                       dict(installation_sha256='0'*64), dict(uid=float(self.uid))):
            self.assertFalse(matches_installation(dict(f.receipt, **change), **fields))
        # A copied receipt grants neither ownership nor a clean-up operation.
        other = Fixture(self.phone, self.apk, DIGEST)
        other.receipt.update(f.receipt)
        self.assertRaises(Blocked, other.remove)
        del f.receipt['installation_sha256']
        self.assertRaises(Blocked, f.remove)
        self.assertNotIn('installation_sha256', f.receipt)
        self.assertEqual(self.writes, ['install'])

    def test_second_read_drift_or_timeout_never_claimed(self):
        first = self.uid, self.location, datetime.fromisoformat(self.stamp)
        for second in ((self.uid, self.location, first[2]+timedelta(seconds=1)),
                       (self.uid, self.location.replace('more', 'other'), first[2]),
                       Blocked('夹具命令未确认')):
            self.installed = False
            f = Fixture(self.phone, self.apk, DIGEST)
            with patch.object(f, '_installed', side_effect=[first, second]):
                self.assertRaises(Blocked, f.install)
            self.assertTrue(f.uncertain)
            self.assertFalse(f.owned or f.receipt['installed'] or f.receipt['uid_verified'])
            for action in (f.install, f.check, f.remove):
                self.assertRaises(Blocked, action)
            self.assertNotIn('installation_sha256', f.receipt)
        self.assertEqual(self.writes, ['install']*3)

    def test_preexisting_or_appeared_during_scan(self):
        f = self.fixture
        self.installed = True
        self.assertRaises(Blocked, f.absent)
        self.installed = False
        f.absent()
        self.installed = True
        self.assertRaises(Blocked, f.install)
        self.assertRaises(Blocked, f.remove)
        self.assertFalse(f.owned or f.uncertain)
        self.assertEqual(self.writes, [])

    def test_preflight_guards(self):
        f = self.fixture
        self.user = '?'
        self.assertRaises(Blocked, f.install)
        self.user = '0'
        listing, self.listing = self.listing, ''
        self.assertRaises(Blocked, f.install)
        self.listing = listing
        self.apk.write_bytes(b'changed')
        self.assertRaises(Blocked, f.install)
        self.assertEqual(self.writes, [])

    def test_install_reply_lost_never_adopt(self):
        self.lost = 'install'
        f = self.fixture
        with self.assertRaises(Blocked) as exc:
            f.install()
        self.assertNotIn(self.phone.serial, str(exc.exception))
        self.assertNotIn('installation_sha256', f.receipt)
        self.assertTrue(f.uncertain)
        self.assertFalse(f.owned)
        self.assertRaises(Blocked, f.install)
        self.assertRaises(Blocked, f.remove)
        self.assertEqual(self.writes, ['install'])

    def test_post_install_digest_mismatch(self):
        self.digest = '0' * 64
        self.assertRaises(Blocked, self.fixture.install)
        self.assertNotIn('installation_sha256', self.fixture.receipt)
        self.assertTrue(self.fixture.uncertain)
        self.assertFalse(self.fixture.owned)
        self.assertRaises(Blocked, self.fixture.remove)
        self.assertEqual(self.writes, ['install'])

    def test_identity_drift_blocks_removal(self):
        for key, value in [('uid', 10124), ('location', self.location.replace('more', 'other')),
                           ('stamp', '2026-01-01 00:00:01'), ('digest', '0' * 64), ('installed', False)]:
            with self.subTest(key=key):
                self.installed = False
                f = Fixture(self.phone, self.apk, DIGEST)
                f.install()
                with patch.object(self, key, value):
                    self.assertRaises(Blocked, f.remove)
                self.assertTrue(f.uncertain)
                self.assertRaises(Blocked, f.remove)
        self.assertNotIn('remove', self.writes)

    def test_no_retry_after_lost_removal_reply(self):
        self.lost = 'remove'
        self._failed_removal()

    def test_success_without_absence_is_not_restoration(self):
        self.keep = True
        self._failed_removal()

    def _failed_removal(self):
        f = self.fixture
        f.install()
        self.assertRaises(Blocked, f.remove)
        self.assertTrue(f.uncertain)
        self.assertFalse(f.receipt['absent_after'])
        self.assertRaises(Blocked, f.remove)
        self.assertEqual(self.writes, ['install', 'remove'])
