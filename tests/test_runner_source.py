"""Detached source overlay and JVM checks; no Android execution."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from scripts import build_runner_source as build


class RunnerSourceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.out = self.root/'review'

    def test_pinned_overlay(self):
        dest = build.prepare(self.out)
        self.assertEqual(sorted(p.name for p in dest.iterdir()),['RunnerLedger.java','RunnerSource.java'])
        for name,pins in build.PINS.items():
            self.assertEqual(build.digest(build.UPSTREAM/'app/src'/name),pins[0])
            self.assertEqual(build.digest(self.out/'server/app/src'/name),pins[1])
        with self.assertRaises(FileExistsError):
            build.prepare(self.out)

    def java_case(self, name, paths, *sources):
        if not shutil.which('javac') or subprocess.run(
                ['javac','-version'],capture_output=True,timeout=10).returncode:
            self.skipTest('JDK needed')
        cp = os.pathsep.join(map(str,[self.root,*paths]))
        subprocess.run(['javac','--release','8','-cp',cp,'-d',self.root,*sources,
                        Path(__file__).with_name(name+'.java')],check=True,timeout=30)
        subprocess.run(['java','-cp',cp,'workbench.runner.'+name],check=True,timeout=10)

    def test_one_instance(self):
        self.java_case('RunnerLedgerCase',[],build.SOURCE/'RunnerLedger.java')

    @unittest.skipUnless(os.getenv('WB_INVENTORY_SDK'), 'SDK 34 required')
    def test_detached_build(self):
        sdk = Path(os.environ['WB_INVENTORY_SDK'])
        build.compile_producer(self.out,sdk)
        build.compile_observer(self.out,sdk)
        dex = (self.out/'classes.dex').read_bytes()
        self.assertIn(b'Lworkbench/runner/RunnerSource;',dex)
        self.assertNotIn(b'ObservationAttempt',dex)
        self.java_case('ObserverOrderCase',[self.out/'observer',sdk/'platforms/android-34/android.jar'])
