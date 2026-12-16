"""Offline fixture build. Python 3.11+, JDK 17+, Android SDK platform/build-tools 34+."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parent
APK = ROOT / "clone-probe.apk"


def toolchain(sdk):
    """Use an installed SDK. The manifest target stays 35 even with API 34 tools."""
    platforms = [p for p in (sdk / "platforms").glob("android-*/android.jar")
                 if re.fullmatch(r"android-\d+", p.parent.name)
                 and int(p.parent.name[8:]) >= 34]
    versions = [p for p in (sdk / "build-tools").glob("*")
                if re.fullmatch(r"\d+\.\d+\.\d+", p.name) and int(p.name.split(".")[0]) >= 34]
    if not platforms or not versions:
        raise SystemExit("Requires local platform 34+ and stable build-tools 34+.")
    android = max(platforms, key=lambda p: int(p.parent.name[8:]))
    tools = max(versions, key=lambda p: tuple(map(int, p.name.split("."))))
    return android, tools


def manifest_bytes(source, label_suffix=None):
    raw = source.read_bytes()
    if label_suffix is None:
        return raw
    if not re.fullmatch(r"[0-9A-F]{8}", label_suffix):
        raise SystemExit("--label-suffix requires exactly eight uppercase hexadecimal digits.")
    label = b'android:label="ATW V03 Probe"'
    if raw.count(label) != 1 or raw.count(b'android:label=') != 1:
        raise SystemExit("Expected exactly one ATW V03 Probe label.")
    return raw.replace(label, b'android:label="ATW V03 Probe ' + label_suffix.encode("ascii") + b'"')


def build(label_suffix=None):
    if APK.exists():
        raise SystemExit("Output already exists. Reuse the same APK for both sessions.")
    manifest = manifest_bytes(ROOT / "AndroidManifest.xml", label_suffix)
    sdk = os.getenv("ANDROID_SDK_ROOT") or os.getenv("ANDROID_HOME")
    if not sdk:
        raise SystemExit("Set ANDROID_SDK_ROOT to a local Android SDK.")
    sdk = Path(sdk).resolve()
    android, tools = toolchain(sdk)
    env = dict(os.environ, PROBE_PASS=secrets.token_hex(16))

    with tempfile.TemporaryDirectory(dir=ROOT) as directory:
        tmp = Path(directory)

        def run(command, *args):
            search = os.environ["PATH"] if command in ("javac", "keytool") else str(tools)
            executable = shutil.which(command, path=search)
            if not executable:
                raise SystemExit(f"Missing local tool {command}")
            subprocess.run([executable, *map(str, args)], check=True, cwd=tmp, env=env)

        (tmp / "AndroidManifest.xml").write_bytes(manifest)
        (tmp / "gen").mkdir()
        (tmp / "classes").mkdir()
        run("aapt2", "compile", "--dir", ROOT / "res", "-o", "res.zip")
        run("aapt2", "link", "-I", android, "--manifest", tmp / "AndroidManifest.xml",
            "--java", "gen", "-o", "base.apk", "res.zip")
        run("javac", "-encoding", "UTF-8", "-source", "8", "-target", "8",
            "-bootclasspath", android, "-d", "classes", ROOT / "MainActivity.java", ROOT / "MarkerGuard.java",
            *sorted((tmp / "gen").rglob("*.java")))
        run("d8", "--lib", android, "--min-api", 26, "--output", tmp,
            *sorted((tmp / "classes").rglob("*.class")))
        with ZipFile(tmp / "base.apk", "a") as apk:
            apk.write(tmp / "classes.dex", "classes.dex")
        run("zipalign", "4", "base.apk", "aligned.apk")
        run("keytool", "-genkeypair", "-alias", "probe", "-keystore", "test.p12",
            "-storetype", "PKCS12", "-storepass:env", "PROBE_PASS", "-keypass:env",
            "PROBE_PASS", "-keyalg", "RSA", "-keysize", 2048, "-validity", 365,
            "-dname", "CN=Offline Fixture")
        run("apksigner", "sign", "--ks", "test.p12", "--ks-pass", "env:PROBE_PASS",
            "--out", "signed.apk", "aligned.apk")
        run("apksigner", "verify", "--verbose", "signed.apk")
        with APK.open("xb") as output:
            output.write((tmp / "signed.apk").read_bytes())
    print(APK.name, sha256(APK.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--label-suffix", metavar="XXXXXXXX",
                        help="Eight uppercase hex digits. Build once in a fresh copy for both sessions.")
    build(parser.parse_args().label_suffix)
