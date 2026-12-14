"""Build the review-only UIA2 10.7.6 APK pair. No installation, signing or tests.

python3.12 -m scripts.build_unsigned_pair --sdk SDK --jdk JDK17 \
  --distribution gradle-8.13-bin.zip --modules CACHE/caches/modules-2 OUTPUT

Use isolated SDK (platform 34, tools 34 and AGP-required 35.0.0; no platform-tools)
and an independently prepared, trusted Gradle module cache. Only the pinned
distribution and detached project run; no user Gradle scripts or user home.
"""
import argparse
from pathlib import Path
import re
import shutil
import subprocess
import zipfile

from scripts.verify_deployment_inputs import check_discovery
from scripts.build_runner_source import ROOT, digest, prepare

DIST = '20f1b1176237254a6fc204d8434196fa11a4cfb387567519c61556e8710aed78'
AGP = '70ac2052cf9dc79fdc4822b8bd83ca2fdb9719d4d9a8321a9cae237bdf5c20fc'
PINS = {
    'build.gradle.kts': 'e35025a920d121a67a6c5fac3f16953743cb172874862f58f8838b4502e9fecb',
    'app/build.gradle.kts': 'f80b0e3f2200aca962350422a244ca349663036193721f05161f4e8a66557cbe',
    'vendor/build.gradle.kts': '80663519f8031772c9e10a2e8f5a28f8b6f9c295b33b945795c671ad9c36cc6f',
    'settings.gradle.kts': 'bd1e4060f18cdd9cd26552686a908b04e3010df99d9862e73771c01e0ef1158d',
    'gradle.properties': '4ae10ad40e8383726346b8ac85b4cda6042def15f6e14c2c85c6400c106be89f',
    'gradle/libs.versions.toml': 'ba00c2f811e9d4f62932ba4697a625cf1e68c4b40e002a08ba3a95ad96baa4dc',
}
TASKS = (':app:assembleServerDebug', ':app:assembleServerDebugAndroidTest')
GUARD = '''
gradle.taskGraph.whenReady {
    // These two write version metadata even for unsigned APKs; never allow
    // validateSigning (which may generate the default Android debug key).
    val metadata = setOf(":app:writeServerDebugSigningConfigVersions",
                         ":app:writeServerDebugAndroidTestSigningConfigVersions")
    val denied = Regex("sign|keystore|adb|install|connected|device|upload|publish", RegexOption.IGNORE_CASE)
    check(allTasks.none { it.path !in metadata && it.name.contains(denied) })
}
'''


def configure(project):
    if any(digest(project/name) != pin for name, pin in PINS.items()):
        raise ValueError('runner_build_inputs_changed')
    app = project/'app/build.gradle.kts'
    # Remove upstream demo download, install, and connected test hooks entirely.
    text = app.read_text().split('val apiDemosApkFile', 1)[0]
    marker = 'getByName("debug") {'
    if text.count(marker) != 1:
        raise ValueError('runner_debug_variant_unknown')
    # Upstream emits wall time into both BuildConfig classes. Use an explicit
    # non-time review sentinel, never an enrollment or issuance timestamp.
    clock = '${System.currentTimeMillis()}'
    if text.count(clock) != 1:
        raise ValueError('runner_timestamp_unknown')
    text = text.replace(clock, '0')
    app.write_text(text.replace(marker, marker+'\n            signingConfig = null'))
    with (project/'build.gradle.kts').open('a') as root:
        root.write(GUARD)


def inspect(apk, tools, test):
    before = digest(apk)
    with zipfile.ZipFile(apk) as z:
        entries = z.namelist()
        if (len(entries) != len(set(entries)) or z.testzip() is not None or
                any(re.fullmatch(r'META-INF/[^/]+\.(RSA|DSA|EC|SF)', n, re.I) for n in entries)):
            raise ValueError('runner_archive_invalid')
        with apk.open('rb') as stream:
            stream.seek(z.start_dir - 16)
            if stream.read(16) == b'APK Sig Block 42':
                raise ValueError('runner_signing_block')
        dex = [z.read(n) for n in entries if re.fullmatch(r'classes[0-9]*\.dex', n)]
        marker = b'Lworkbench/runner/RunnerSource;'
        if not any(marker in d for d in dex):
            raise ValueError('runner_source_absent')
    dump = subprocess.check_output([tools/'aapt2','dump','badging',apk], timeout=30)
    package = b'io.appium.uiautomator2.server' + (b'.test' if test else b'')
    if not dump.startswith(b"package: name='"+package+b"'") or digest(apk) != before:
        raise ValueError('runner_package_mismatch')
    xml = subprocess.check_output([tools/'aapt2','dump','xmltree','--file',
                                       'AndroidManifest.xml',apk], timeout=30)
    check_discovery('server-test' if test else 'server',xml.decode())
    if test:
        if (xml.count(b'E: instrumentation ') != 1 or
                b'android:targetPackage(0x01010021)="io.appium.uiautomator2.server"' not in xml
                or b'androidx.test.runner.AndroidJUnitRunner' not in xml):
            raise ValueError('runner_instrumentation_mismatch')
    elif b"versionCode='285' versionName='10.7.6'" not in dump.splitlines()[0]:
        raise ValueError('runner_version_mismatch')
    if digest(apk) != before:
        raise ValueError('runner_output_changed')
    return before


def build(out, sdk, jdk, distribution, modules):
    out = out.resolve()
    if (out.is_relative_to(ROOT) or digest(distribution) != DIST
            or (sdk/'platform-tools').exists() or not (sdk/'build-tools/35.0.0').is_dir()):
        raise ValueError('runner_output_or_distribution')
    prepare(out)
    project = out/'server'
    configure(project)
    home = out/'home'
    home.mkdir()
    shutil.copytree(modules, out/'cache/caches/modules-2',
                    ignore=shutil.ignore_patterns('*.lock', 'gc.properties'))
    agp = out/'cache/caches/modules-2/files-2.1/com.android.tools.build/gradle/8.13.1'
    plugin, = agp.glob('*/gradle-8.13.1.jar')
    if digest(plugin) != AGP:
        raise ValueError('runner_plugin_changed')
    subprocess.run(['/usr/bin/unzip','-q',distribution,'-d',out], check=True, timeout=90)
    jdk = jdk.resolve()
    env = dict(HOME=str(home), JAVA_HOME=str(jdk), PATH=f'{jdk}/bin:/usr/bin:/bin',
               JAVA_OPTS=f'-Duser.home={home}',
               GRADLE_USER_HOME=str(out/'cache'), ANDROID_USER_HOME=str(home/'.android'),
               ANDROID_HOME=str(sdk.resolve()))
    subprocess.run([out/'gradle-8.13/bin/gradle','--no-daemon','--offline',
                    f'-Duser.home={home}','-Pandroid.builder.sdkDownload=false',
                    '--no-watch-fs','--max-workers=3','--console=plain',*TASKS],
                   env=env,cwd=project,check=True,timeout=600)
    root = project/'app/build/outputs/apk'
    pair = []
    for test in (False, True):
        folder = (root/'androidTest' if test else root)/'server/debug'
        apk, = folder.glob('*.apk')
        pair.append((apk,inspect(apk, sdk/'build-tools/34.0.0',test)))
    for apk, sha in pair:
        print(sha, apk.relative_to(out))
    return pair


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ('sdk','jdk','distribution','modules'):
        cli.add_argument('--'+arg, type=Path, required=True)
    cli.add_argument('output',type=Path)
    args = cli.parse_args()
    build(args.output,args.sdk,args.jdk,args.distribution,args.modules)
