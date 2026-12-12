"""Run the real module entry and check the OS exit status after final flush."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


# Test-local factory in the child. Report generation and CLI exit are real.
HOOK = """
import functools, os
from types import SimpleNamespace
from workbench import cli, observed_html
from workbench.observed_trace import ObservedTrace
class Device:
    observed_home=True
    metadata={'start_mode':'observed_home'}
    def __init__(self,package,serial=None):
        self.observer=SimpleNamespace(trace=ObservedTrace('fixture'))
    def __enter__(self): return self
    def __exit__(self,*args): pass
    def observed_entry(self,step): return False
    def observe_home(self):
        if os.environ['TEST_WORK_ERROR']=='yes': raise ValueError('fixture_work_failed')
        return '<hierarchy><node package="example.app" text="Home"/></hierarchy>'
cli.execute=functools.partial(cli.execute,device_factory=Device)
def no_html(*args): raise OSError('fixture_html_error')
observed_html.render=no_html
link=os.link
def link_optional(src,dst,*args,**kwargs):
    if os.environ['TEST_SIDECAR']=='no' and dst.name=='report-errors.json':
        raise PermissionError('fixture_sidecar_error')
    return link(src,dst,*args,**kwargs)
os.link=link_optional
"""


class DiagnosticProcessTests(unittest.TestCase):
    def test_process_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            project=Path(__file__).resolve().parents[1]
            (root/'sitecustomize.py').write_text(HOOK,encoding='utf-8')
            for broken,sidecar,failed in ((True,True,False),(True,False,False),
                                          (True,False,True),(False,False,True)):
                with self.subTest(broken=broken,sidecar=sidecar,failed=failed):
                    out=root/f'out-{broken}-{sidecar}-{failed}'
                    env={**os.environ,'PYTHONPATH':os.pathsep.join(map(str,(root,project))),
                         'PYTHONIOENCODING':'utf-8','TEST_WORK_ERROR':'yes' if failed else 'no',
                         'TEST_SIDECAR':'yes' if sidecar else 'no'}
                    env.pop('PYTHONUNBUFFERED',None)
                    read,write=os.pipe()
                    os.close(read)  # Reader is gone before the interpreter starts.
                    try:
                        child=subprocess.run([sys.executable,'-m','workbench','run','--package','example.app',
                            '--max-actions','0','--output',str(out)],env=env,cwd=root,
                            stdout=subprocess.PIPE,stderr=write if broken else subprocess.PIPE,timeout=20)
                    finally:os.close(write)
                    folder,=out.iterdir()
                    data=json.loads((folder/'report.json').read_bytes())
                    self.assertEqual(data['errors'],['fixture_work_failed'] if failed else [])
                    self.assertEqual(data['exit_code'],2 if failed else 0)
                    self.assertIn(f"退出码 {data['exit_code']}",child.stdout.decode('utf-8'))
                    self.assertTrue((folder/'issues.md').is_file())
                    self.assertNotIn('](observed-home.html)',(folder/'coverage.md').read_text(encoding='utf-8'))
                    self.assertFalse((folder/'observed-home.html').exists())
                    artifact=folder/'report-errors.json'
                    self.assertEqual(artifact.exists(),sidecar)
                    if sidecar:self.assertEqual(json.loads(artifact.read_bytes()),[dict(phase='observed_html',type='OSError')])
                    if not broken:self.assertIn(b'diagnostic_write_failed PermissionError',child.stderr)
                    self.assertEqual(child.returncode,data['exit_code'])
