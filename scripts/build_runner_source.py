"""Prepare detached 10.7.6 sources and compile separate peer DEX files, never APKs."""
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
    "main/AndroidManifest.xml": (
        "90da7fc65782e065d6d13d51413075343ccf72c7894298a8a99caaaa8edc9ddf",
        "1c25fd5f9eb8ec28d93b8ba7919a6a825ac3923a71b7ca590e86ff66eeb981aa"),
    "main/java/io/appium/uiautomator2/server/AndroidServer.java": (
        "055e8c9f68ff57ac26aa58a06170af86a481d48a8757db50869a8609ec90d228",
        "967564d48ca183157efa1e1fcaf9b68f0b724dd4ce27645991e915e15c9b1f24"),
    "main/java/io/appium/uiautomator2/http/HttpServer.java": (
        "2100c65fd62eb1e5cb909934707d0c16aca9219d4731d43d511d8ba4337f9296",
        "d38be0f9b56d5d148aaed7c2a685a9d34c94835549390ee0610e758a6698fc6b"),
    "androidTestServer/java/io/appium/uiautomator2/server/test/AppiumUiAutomator2Server.java": (
        "94f55733d2de0f12d21a40543f76ba586500ad29e3e689f615d74da7e5deec51",
        "aa9b5ddf207917334a3defae6c68e16742898b45b4b630da2a768449f52f07fd"),
    "main/java/io/appium/uiautomator2/model/settings/Settings.java": (
        "cbf74b952c3dbf083c4e479dbeb1b0c1f4fcf5cd7b81d609db149cf902a2584f",
        "81363fdbc909bf10c9e86c3a6b4cbbb5e412737afbe083abfdfa64a5721580ba"),
    "main/java/io/appium/uiautomator2/model/NotificationListener.java": (
        "2e277d0094712a15b80c5bbd4a9efa4755bd2093468a2b83a6dfbab7b91d6aec",
        "f768352779f1106bcf504de66b6709051e57302191105770a6d4e9332b5d71ad"),
    "main/java/io/appium/uiautomator2/utils/ActivityOrientationListener.java": (
        "ed0a99ccad77106c2b0e17b76f8223a530c0eeeab0c474a09908c300ed1f90bd",
        "1965f9adf6bca4a63ffa10f09a0b9fd207fb2bb0c22088594bdcb169258cd6fd"),
    "main/java/io/appium/uiautomator2/server/ServerInstrumentation.java": (
        "40cc0322ad98112e54930366a1e338e5b34d1c66a40d2dc7351cb139bac0b6a5",
        "e5861840ca1af24d98c97f8661871df67ed3588840ba96cb73ad8acc531e83f5"),
    HANDLERS + "NewSession.java": (
        "36da8bcd539d5ba30c94aaf1c911b380eae67c9549a9a4bcdbc7d531a7e97a5a",
        "0cbcb957ce9ad093129e1543b4ffb31589793acc471217a53b9dd50e6577e8dd"),
    HANDLERS + "DeleteSession.java": (
        "0ef2af385bc368fc769ace67517df4aff49b48a3e41ca94aa1ecaae6014fe5ab",
        "75d2da18cb35a95bb96f30579c9c218dae7f938f3c6d1d9cbfc9baffafd97668"),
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
    for name in ('RunnerLedger.java', 'RunnerSource.java', 'PeerWire.java', 'RunnerLink.java'):
        shutil.copyfile(SOURCE / name, dest / name)
    for name in ('Discovery.java', 'RunnerEntry.java'):
        shutil.copyfile(SOURCE/'discovery'/name, dest/name)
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


def compile_observer(out, sdk, *, service=False, measure=digest, software=False):
    # Compile the observer veto separately. Never bundle the observer with the runner.
    android = sdk/'platforms/android-34/android.jar'
    base = SOURCE.parent
    admission = ([ROOT/'adapters/local_test/CarrierAdmission.java',
                  ROOT/'adapters/local_test/BootReviewV2.java'] if software else
                 [SOURCE/'CarrierAdmission.java'])
    dest = out/'observer'
    dest.mkdir()
    subprocess.run(['javac','--release','8','-proc:none','-cp',android,'-d',dest,
                    base/'HelperSample.java',base/'FixedHelperInventory.java',base/'OwnedPeerWatch.java',
                    base/'companion/InventoryPair.java',base/'companion/ObservationAttempt.java',
                    SOURCE/'ObserverCorrelation.java', SOURCE/'ObserverInbox.java',
                    SOURCE/'PeerWire.java', SOURCE/'RunnerLedger.java',
                    SOURCE/'HandoffState.java',
                    *([SOURCE/'discovery/Discovery.java', SOURCE/'discovery/ObserverDiscovery.java',
                       *admission,base/'observer/BootstrapInstrumentation.java',base/'observer/Carrier.java',
                       base/'observer/ObserverService.java',base/'observer/RunnerRecipient.java',
                       base/'observer/RedemptionProof.java',base/'observer/ObserverActivation.java',
                       base/'observer/ObserverApplication.java',base/'observer/ActivationDelivery.java']
                      if service else [])],check=True,timeout=60)
    observed = out/'observed'
    observed.mkdir()
    subprocess.run([sdk/'build-tools/34.0.0/d8','--lib',android,'--min-api','29',
                    '--output',observed,*sorted(dest.rglob('*.class'))],check=True,timeout=60)
    return measure(observed/'classes.dex')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sdk',type=Path,required=True)
    parser.add_argument('output',type=Path)
    args = parser.parse_args()
    print('producer-only dex sha256:',compile_producer(args.output,args.sdk))
    print('observer dex sha256:',compile_observer(args.output,args.sdk))
