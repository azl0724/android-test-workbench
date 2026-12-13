import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from workbench.cli import main
from workbench.device_lease import DeviceLease
from workbench.reader_config import SCOPE
from workbench.retained_identity import _SCRIPT, _parse


class PartialPipelineTests(unittest.TestCase):
    def script(self,*,user='0',count='1',rc='0',last_user=None,last_version='one',label='',timeout=''):
        # All Android commands are shell functions; no ADB, Android or network.
        fixture="""
am(){ if test -e "$D/u"; then echo "$LAST"; else touch "$D/u"; echo "$U"; fi; }
cmd(){ printf '%s\\n' "$N activities found:" '  ActivityInfo:' '    name=.Main' '    packageName=com.pengyou.cloneapp' "$LABEL"; return "$RC"; }
dumpsys(){ if test -e "$D/v"; then v="$VERSION"; pass=second; else touch "$D/v"; v=one; pass=first; fi
 printf '%s\\n' 'Packages:' '  Package [com.pengyou.cloneapp] (fixture):' '    versionCode=7 minSdk=21 targetSdk=30' "    versionName=$v"
 case "$TIMEOUT" in "$pass-out") echo '*** SERVICE package DUMP TIMEOUT ***';; "$pass-err") echo '*** SERVICE package DUMP TIMEOUT ***' >&2;; esac
 return 0; }
"""
        with tempfile.TemporaryDirectory() as d:
            return subprocess.run(['/bin/bash','-c',fixture+_SCRIPT],capture_output=True,
                                  env=dict(PATH='/usr/bin:/bin',U=user,N=count,RC=rc,D=d,
                                           LAST=last_user or user,VERSION=last_version,LABEL=label,TIMEOUT=timeout))

    def test_user_candidate_and_upstream_failure(self):
        result=self.script()
        self.assertEqual(result.returncode,0)
        self.assertEqual(_parse(result.stdout).version_code,7)
        for kwargs,code in [(dict(user='10'),51),(dict(count='2'),52),(dict(rc='1'),52)]:
            result=self.script(**kwargs)
            self.assertEqual(result.returncode,code)
            self.assertNotIn(b'--END--',result.stdout)

    def test_final_user_or_version_change_returns_zero_output(self):
        for args,expected in [(dict(last_user='1'),51),(dict(last_version='two'),53),
                              (dict(last_version='null'),53)]:
            r=self.script(**args)
            self.assertEqual((r.returncode,r.stdout,r.stderr),(expected,b'',b''))

    def test_projection_never_exports_resource_id_icon_or_sdk(self):
        for res,label,want in [('0','Fixture','Fixture'),('0','null',None),('0x123','Fixture',None)]:
            r=self.script(label=f'    labelRes={res} nonLocalizedLabel={label} icon=0xff banner=0x12 logo=0')
            self.assertEqual(r.returncode,0)
            got=_parse(r.stdout)
            self.assertEqual(got['launcher_label'] if isinstance(got,dict) else None,want)
            for denied in (b'icon=',b'labelRes=',b'0xff',b'Sdk=',b'banner=',b'logo='):
                self.assertNotIn(denied,r.stdout)

    def test_zero_exit_dump_timeout_is_not_a_snapshot(self):
        for t in ('first-out','first-err','second-out','second-err'):
            r=self.script(timeout=t)
            self.assertEqual((r.returncode,r.stdout,r.stderr),(53,b'',b''))

    def test_duplicate_or_unknown_label_trailer_is_not_missing_label(self):
        for tail in ('banner=0 banner=0','newField=0','icon=0'):
            r=self.script(label='labelRes=0 nonLocalizedLabel=Fixture icon=0 '+tail)
            self.assertEqual((r.returncode,r.stdout),(52,b''))

    def test_private_audit_and_cli_share_reason(self):
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,HOME=d):
            lease=DeviceLease('fixture')
            with lease:pass
            state=next(lease.directory.glob('*.state'))
            original=state.read_bytes()
            cfg=Path(d)/'config'
            cfg.write_text(json.dumps(dict(SCOPE,serial='fixture',sdk=d)))
            cfg.chmod(0o600)
            reason='identity_partial_launcher_label_unavailable'
            # The real parsing/consumption path is covered by RetainedTests;
            # isolate just the reporting / quarantine boundary here.
            fields=dict(package='com.pengyou.cloneapp',version_name='one',
                        version_code=7,activity='.Main',launcher_label=None)
            observation=dict(status='partially_observed',reason=reason,fields=fields,
                             unavailable_fields=['launcher_label'])
            with patch('workbench.lease_recovery.identity_snapshot',return_value=observation), \
                 patch('workbench.lease_recovery.host_reader_snapshot',return_value={}), \
                 patch('workbench.lease_recovery.automation_listener_snapshot',return_value='unsupported'), \
                 contextlib.redirect_stderr(io.StringIO()) as stderr:
                code=main(['inspect-quarantine','--guest-read-config',str(cfg),'--attended-installed-identity'])
            report=json.loads(next(lease.directory.glob('*.reconcile.*')).read_text())
            self.assertEqual(report['current']['installed_identity'],observation)
            self.assertIn('quarantine_retained: '+reason+'；部分观察',stderr.getvalue())
            self.assertIn('桌面标签未获取',stderr.getvalue())
            self.assertEqual(code,2)
            self.assertEqual(state.read_bytes(),original)
