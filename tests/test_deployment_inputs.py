"""Comparison only: no policy, signed file, secret, or device is created."""
from pathlib import Path
import unittest
from scripts.verify_deployment_inputs import android_set,verify
from workbench.run_helper_builds import _BUILDS


class DeploymentInputTests(unittest.TestCase):
    def test_no_anchor_no_reads(self):
        with self.assertRaisesRegex(ValueError,'deployment_policy_missing'):
            verify(Path('absent'),None,None)

    def test_package_roles_and_noninterchangeable_bytes(self):
        rows=[[p.package,p.sha256,p.artifact_signer] for p in _BUILDS]
        rows.append(['workbench.diagnostics.observer','f'*64,'e'*64])
        with self.assertRaises(ValueError):android_set(rows)
        rows[0][1],rows[1][1]='1'*64,'2'*64
        android_set(rows)
        for i,j,value in ((0,1,rows[1][1]),(1,2,'b'*64),(2,1,'c'*64),
                          (3,0,rows[0][0]),(1,1,_BUILDS[0].sha256)):
            wrong=[r[:] for r in rows]
            wrong[i][j]=value
            with self.assertRaises(ValueError):android_set(wrong)
