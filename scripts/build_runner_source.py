"""Prepare detached 10.7.6 sources and compile the producer only, never APKs."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / "references/appium-android/packages/uiautomator2-server"
SOURCE = ROOT / "adapters/android/runner"
HANDLERS = "main/java/io/appium/uiautomator2/handler/"
PINS = {
    "androidTestServer/java/io/appium/uiautomator2/server/test/AppiumUiAutomator2Server.java": (
        "94f55733d2de0f12d21a40543f76ba586500ad29e3e689f615d74da7e5deec51",
        "efe37a5f13cf089723664c7dbfdd9f311d13103ae28d5e820e25e0ff1f658208"),
    HANDLERS + "NewSession.java": (
        "36da8bcd539d5ba30c94aaf1c911b380eae67c9549a9a4bcdbc7d531a7e97a5a",
        "023980316f9932b21d7e92b1c57e2cd1b7503c5f7a7942c5da94a7e1f9a39aeb"),
    HANDLERS + "DeleteSession.java": (
        "0ef2af385bc368fc769ace67517df4aff49b48a3e41ca94aa1ecaae6014fe5ab",
        "cc7c480eaa0db7070bcd41c3123676554b2af00b2a8df50a9c59be69659dbd9c"),
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare(out):
    if out.resolve().is_relative_to(ROOT / 'references'):
        raise ValueError('immutable_reference')
    out.mkdir(mode=0o700)
    project = out / 'server'
    shutil.copytree(UPSTREAM, project, ignore=shutil.ignore_patterns(
        'local.properties', '.gradle', '.idea', '*.keystore', '*.jks', 'build'))
    src = project / "app/src"
    for stage in (0, 1):
        if stage:
            subprocess.run(['git','apply','--no-index',SOURCE/'boundaries.patch'],
                           cwd=project,check=True,timeout=15)
        for path, pins in PINS.items():
            if digest(src / path) != pins[stage]:
                raise ValueError("upstream_boundary_changed:" + path)
    dest = src / 'main/java/workbench/runner'
    dest.mkdir(parents=True)
    for name in ('RunnerLedger.java', 'RunnerSource.java'):
        shutil.copyfile(SOURCE / name, dest / name)
    return dest


def compile_producer(out, sdk):
    dest = prepare(out)
    android = sdk/'platforms/android-34/android.jar'
    classes = out/'classes'
    classes.mkdir()
    subprocess.run(['javac','--release','8','-proc:none','-cp',android,'-d',classes,
                    *sorted(dest.glob('*.java'))],check=True,timeout=60)
    subprocess.run([sdk/'build-tools/34.0.0/d8','--lib',android,'--min-api','29',
                    '--output',out,*sorted(classes.rglob('*.class'))],check=True,timeout=60)
    return digest(out/'classes.dex')


def compile_observer(out, sdk):
    # Compile the observer veto separately. Never bundle the observer with the runner.
    android = sdk/'platforms/android-34/android.jar'
    base = SOURCE.parent
    dest = out/'observer'
    dest.mkdir()
    subprocess.run(['javac','--release','8','-proc:none','-cp',android,'-d',dest,
                    base/'HelperSample.java',base/'FixedHelperInventory.java',base/'OwnedPeerWatch.java',
                    base/'companion/InventoryPair.java',base/'companion/ObservationAttempt.java',
                    SOURCE/'ObserverCorrelation.java'],check=True,timeout=60)
    return digest(dest/'workbench/runner/ObserverCorrelation.class')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sdk',type=Path,required=True)
    parser.add_argument('output',type=Path)
    args = parser.parse_args()
    print('producer-only dex sha256:',compile_producer(args.output,args.sdk))
    print('observer veto class sha256:',compile_observer(args.output,args.sdk))
