"""Build input for an isolated, separately named Appium Android test server.

Only use a disposable clean checkout. No APK installation, signing or phone access.
"""
from hashlib import sha1
from pathlib import Path
import json
import re
import subprocess
import sys


UPSTREAM = "31de0505539af35602cbe62519d95702702b8195"
MODULE = Path("packages/uiautomator2-server")
JAVA = "app/src/main/java/io/appium/uiautomator2/"
CREATED = "app/src/main/java/dev/workbench/capture"
APPLICATION_ID = "dev.workbench.uiautomator2.server"
HERE = Path(__file__).resolve().parent
INPUTS = {
    "app/build.gradle.kts": "e1e3dac4389f7275a1128c44e86d35716647a235",
    "app/src/main/AndroidManifest.xml": "e08d7618d760b1661ad9798c1ef3af68f3661cdb",
    "app/src/main/java/io/appium/uiautomator2/http/HttpServer.java": "c6f5dc040eec9b1bd632fac22af4938e7e57f0cf",
    "app/src/main/java/io/appium/uiautomator2/utils/Logger.java": "7a3d46fcbde5fbbd872374e4b22ed703bab57727",
    "app/src/main/java/io/appium/uiautomator2/server/AppiumServlet.java": "3fa06c85e75fdaef58becf59037551892d751712",
    "app/src/main/java/io/appium/uiautomator2/server/ServerInstrumentation.java": "4f3f1266d8469a0350ff5fc23cf38ab552e53dbd"
}
ADDITIONS = ("AndroidCapture.java", "PairedCapture.java",
             "integration/AtwPair.java", "integration/AtwBarrier.java")


def replace(text, old, new, count=1):
    if text.count(old) != count:
        raise ValueError("Upstream source does not match the reviewed release")
    return text.replace(old, new)


def edits(inputs):
    app = "app/build.gradle.kts"
    manifest = "app/src/main/AndroidManifest.xml"
    http = JAVA + "http/HttpServer.java"
    servlet = JAVA + "server/AppiumServlet.java"
    instrumentation = JAVA + "server/ServerInstrumentation.java"
    logger = JAVA + "utils/Logger.java"
    out = dict(inputs)
    out[app] = replace(inputs[app], 'applicationId = "io.appium.uiautomator2.server"',
                       f'applicationId = "{APPLICATION_ID}"')
    out[manifest] = replace(inputs[manifest], 'android:allowBackup="true"', 'android:allowBackup="false"')
    out[http] = replace(inputs[http], 'bootstrap.bind(port)', 'bootstrap.bind("127.0.0.1", port)')
    out[instrumentation] = replace(inputs[instrumentation], '            startMjpegServer();',
                                   '            // This build never serves a video stream.')
    # Keep diagnostic severity without writing a response, UI string or throwable.
    out[logger], n = re.subn(r'android\.util\.Log\.([iewd])\(TAG, getString\(\w+\)(?:, throwable)?\);',
                              r'android.util.Log.\1(TAG, "ATW restricted test server");', inputs[logger])
    if n != 5:
        raise ValueError("Unexpected logger")
    source = '        register(getHandler, new Source("/session/:sessionId/source"));'
    route = '        register(postHandler, new dev.workbench.capture.AtwPair("/session/:sessionId/appium/atw_pair"));'
    out[servlet] = replace(inputs[servlet], source, source + '\n' + route)
    # Scheduled steps retain results and have no per-step barrier guard.
    out[servlet], n = re.subn(r'^ +register\(postHandler, new (?:ScheduleAction|GetActionHistory|UnscheduleAction)\(.*?;\n',
                               '', out[servlet], flags=re.M)
    if n != 3:
        raise ValueError("Unexpected scheduled actions")
    return out


def prepare(root):
    if root.is_symlink() or not root.is_dir() or root.resolve() in HERE.parents:
        raise ValueError("Need a separate checkout")
    root = root.resolve()
    def git(*args):
        return subprocess.check_output(['git', '-C', str(root), *args], text=True).strip()
    if (Path(git("rev-parse", "--show-toplevel")).resolve() != root or
            git("rev-parse", "HEAD") != UPSTREAM or
            git("status", "--porcelain", "--untracked-files=normal", "--", str(MODULE))):
        raise ValueError("Use a clean, pinned Appium checkout")
    package = root / MODULE
    if json.loads((package / 'package.json').read_bytes())['version'] != '10.7.6':
        raise ValueError("Wrong server version")
    original = {}
    for filename, oid in INPUTS.items():
        p = package / filename
        if p.resolve() != p or p.stat().st_nlink != 1:
            raise ValueError("Linked source")
        raw = p.read_bytes()
        if sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest() != oid:
            raise ValueError("Unexpected upstream blob")
        original[filename] = raw.decode()
    changes = edits(original)
    extra = {Path(f).name: (HERE / f).read_bytes() for f in ADDITIONS}
    target = package / CREATED
    if target.resolve() != target or target.exists():
        raise ValueError("Unexpected overlay directory")
    target.mkdir(parents=True)
    for name, data in extra.items():
        with (target / name).open('xb') as out:
            out.write(data)
    for name, data in changes.items():
        (package / name).write_bytes(data.encode())
    print("Prepared isolated UiAutomator2 10.7.6", APPLICATION_ID, len(changes), len(extra))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Pass the root of a disposable appium-android checkout")
    prepare(Path(sys.argv[1]))
