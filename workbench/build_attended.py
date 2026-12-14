"""Build only this checkout's attended extension with the invoking Python."""
import os
from pathlib import Path
import platform
import subprocess
import sys
import sysconfig
import tempfile

_CHECK = """
from pathlib import Path
import sys
sys.path.insert(0,sys.argv[1])
import workbench
workbench.__path__=[sys.argv[2]]
from workbench import _mac_attended as native
if Path(native.__file__).resolve()!=Path(sys.argv[3]).resolve() or not all(
    callable(getattr(native,name,None)) for name in ('perform_component','console_session','perform_run_resource',
                                                   'sealed_queue','sealed_peer')):
    raise SystemExit('component_native_unavailable')
"""


def main():
    if sys.platform!='darwin' or sys.implementation.name!='cpython':
        raise SystemExit('attended_build_requires_macos_cpython')
    package=Path(__file__).resolve().parent
    if package!=Path.cwd()/'workbench' or sys.argv[1:]:
        raise SystemExit('run from the checkout root: python -m workbench.build_attended')
    suffix=sysconfig.get_config_var('EXT_SUFFIX')
    source=package.parent/'adapters/macos/mac_attended.m'
    if not suffix or '/' in suffix or not source.is_file() or source.is_symlink():
        raise SystemExit('attended_build_inputs')
    target=package/('_mac_attended'+suffix)
    if target.is_symlink():
        raise SystemExit('attended_build_destination')
    def verify(path):
        subprocess.run([sys.executable,'-I','-B','-c',_CHECK,str(package.parent),
                        str(path.parent),str(path)],check=True,timeout=10)
    with tempfile.TemporaryDirectory(dir=package) as stage:
        artifact=Path(stage)/target.name
        subprocess.run(['/usr/bin/xcrun','clang','-bundle','-undefined','dynamic_lookup',
                        '-fobjc-arc','-arch',platform.machine(),'-I'+sysconfig.get_path('include'),
                        str(source),'-framework','Foundation','-framework','LocalAuthentication',
                        '-framework','SystemConfiguration','-framework','ApplicationServices',
                        '-framework','Security','-o',str(artifact)],check=True,timeout=90)
        verify(artifact)
        os.replace(artifact,target)
        verify(target)
    print(platform.python_version(),platform.machine(),target.name,'import verified; no authorization requested')


if __name__=='__main__':
    main()
