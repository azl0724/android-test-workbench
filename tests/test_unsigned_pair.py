"""Detached, local-only build graph checks. No SDK, network or device."""
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from scripts import build_unsigned_pair as pair
from scripts.build_runner_source import UPSTREAM


class PairTests(unittest.TestCase):
    def test_pinned_build_removes_aut_and_requires_unsigned(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in pair.PINS:
            (root/name).parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(UPSTREAM/name, root/name)
        pair.configure(root)
        app = (root/'app/build.gradle.kts').read_text()
        self.assertIn('signingConfig = null', app)
        for key in ('System.currentTimeMillis()', 'installAUT', 'downloadApiDemosApk', 'sdkComponents.adb'):
            self.assertNotIn(key, app)
        self.assertIn('check(allTasks.none', (root/'build.gradle.kts').read_text())
        with self.assertRaisesRegex(ValueError,'runner_build_inputs_changed'):
            pair.configure(root)

    def test_modified_distribution_stops_before_gradle(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        dist = root/'gradle.zip'
        dist.write_bytes(b'not a distribution')
        with patch.object(pair.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'runner_output_or_distribution'):
                pair.build(root/'new',root,root,dist,root)
            run.assert_not_called()
        self.assertFalse((root/'new').exists())
