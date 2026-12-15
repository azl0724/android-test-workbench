import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch,Mock

from workbench import qt_adb_release as release


class ReleaseMemberTests(unittest.TestCase):
    def test_one_deadline_for_members_and_codesign(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (root/'MacOS').mkdir()
        pins={}
        for name in release.MEMBERS:
            data=name.encode()
            (root/name).write_bytes(data)
            pins[name]=hashlib.sha256(data).hexdigest()
        now=[10.0]
        real=release.os.open
        opened=[]
        def opening(path, flags):
            opened.append(path)
            now[0]+=0.25
            return real(path,flags)
        with patch.object(release,'CONTENTS',root),patch.object(release,'MEMBERS',pins), \
             patch('workbench.guest_baseline.time.monotonic',side_effect=lambda:now[0]), \
             patch.object(release.os,'open',side_effect=opening), \
             patch.object(release.subprocess,'run',return_value=Mock(returncode=0)) as verify:
            with self.assertRaisesRegex(ValueError,'deadline'),release.official_qt_adb(10.25):
                self.fail('expired member')
            self.assertEqual(opened,[root/'Info.plist'])
            verify.assert_not_called()
            with release.official_qt_adb(11.25) as (_,stable):
                self.assertEqual(verify.call_args.kwargs['timeout'],0.25)
                now[0]=11.25
                with self.assertRaisesRegex(ValueError,'deadline'):
                    stable()
            def late(*args,**kwargs):
                now[0]=12.25
                return Mock(returncode=0)
            verify.side_effect=late
            with self.assertRaisesRegex(ValueError,'deadline'),release.official_qt_adb(12.25):
                self.fail('late signature')

    def test_fixed_members_signature_and_vnode(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()/'Contents'
        (root/'MacOS').mkdir(parents=True)
        pins={}
        for name in release.MEMBERS:
            data=name.encode();(root/name).write_bytes(data);pins[name]=hashlib.sha256(data).hexdigest()
        with patch.object(release,'CONTENTS',root),patch.object(release,'MEMBERS',pins),\
             patch.object(release.subprocess,'run',return_value=Mock(returncode=0)) as verify:
            with release.official_qt_adb() as (file,check):
                check(); old=(root/'MacOS/adb');old.rename(root/'prior')
                old.write_bytes(b'MacOS/adb')  # even the same bytes in a new vnode
                with self.assertRaisesRegex(ValueError,'image_changed'):check()
            self.assertTrue(file.closed)
            verify.return_value.returncode=1
            with self.assertRaisesRegex(ValueError,'signature'),release.official_qt_adb():pass
            verify.return_value.returncode=0
            for name in pins:
                path=root/name;data=path.read_bytes()
                path.write_bytes(b'other')
                with self.assertRaisesRegex(ValueError,'release_member'),release.official_qt_adb():pass
                path.write_bytes(data)
            path.unlink();path.symlink_to(root/'prior')
            with self.assertRaisesRegex(ValueError,'release_path'),release.official_qt_adb():pass
