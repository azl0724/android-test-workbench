"""Offline test-only observer library; never an instrumentation or launch target."""
import argparse
import hashlib
import io
from pathlib import Path
import subprocess
import tempfile
import zipfile


SRC = Path(__file__).resolve().parents[1] / "adapters/android"
SOURCES = ("FixedHelperInventory", "HelperSample", "OwnedPeerWatch",
           "companion/InventoryPair", "companion/ObservationAttempt")


def bundle(entries):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as out:
        for name, content in sorted(entries.items()):
            out.writestr(zipfile.ZipInfo(name), content)
    return data.getvalue()


def build(sdk):
    android = sdk / "platforms/android-34/android.jar"
    tools = sdk / "build-tools/34.0.0"
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        classes = root / "classes"
        classes.mkdir()
        subprocess.run(["javac", "--release", "8", "-proc:none", "-cp", android,
                        "-d", classes, *(SRC / (s + ".java") for s in SOURCES)],
                       check=True, timeout=60)
        files = {f.relative_to(classes).as_posix(): f.read_bytes()
                 for f in classes.rglob("*.class")}
        if set(files) != {"workbench/diagnostics/" + Path(s).name + ".class" for s in SOURCES}:
            raise ValueError("unexpected_observer_classes")
        manifest = SRC / "companion/AndroidManifest.xml"
        # Validate the manifest and dex the exact archive payload in scratch.
        subprocess.run([tools / "aapt2", "link", "--static-lib", "-I", android,
                        "--manifest", manifest, "-o", root / "resources.zip"],
                       check=True, timeout=30)
        jar = root / "classes.jar"
        jar.write_bytes(bundle(files))
        subprocess.run([tools / "d8", "--lib", android, "--min-api", "29",
                        "--output", root, jar], check=True, timeout=60)
        if not (root / "classes.dex").read_bytes().startswith(b"dex\n"):
            raise ValueError("observer_dex_missing")
        return bundle({"AndroidManifest.xml": manifest.read_bytes(),
                       "classes.jar": jar.read_bytes(), "R.txt": b""})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, required=True)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.suffix != ".aar":
        parser.error("expected a new .aar file")
    payload = build(args.sdk)
    with args.output.open("xb") as dest:
        dest.write(payload)
    print("test-only observer AAR sha256:", hashlib.sha256(payload).hexdigest())
