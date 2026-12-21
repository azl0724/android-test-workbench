"""Prepare a separate Appium 3.9.0 home from a verified 8.7.3 installation.

Only copies files. Never invokes npm, adb, node, Appium or an installer.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import stat


HERE = Path(__file__).resolve().parent
NAME = "appium-uiautomator2-driver"
ENTRY = Path("build/lib/index.js")
PACKAGES = ENTRY.parent / "uiautomator2-server/packages.js"
MARKER = "ATW_CAPTURE_DRIVER_8_7_3_READY_V1"
OLD_PACKAGE = "io.appium.uiautomator2.server"
SERVER = "dev.workbench.uiautomator2.server"
CACHE = Path("node_modules/.cache/appium/extensions.yaml")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_release(driver):
    for path in (Path("package.json"), ENTRY, PACKAGES,
                 PACKAGES.with_name("core.js"), PACKAGES.with_name("session.js")):
        p = driver / path
        require(p.resolve(strict=True) == p and p.is_file(), "Unexpected driver build path")
    meta = json.loads((driver / "package.json").read_text(encoding="utf-8"))
    require(meta.get("name") == NAME and meta.get("version") == "8.7.3" and
            meta.get("type") == "module" and meta.get("main") == "./" + str(ENTRY) and
            meta["exports"]["."]["import"] == meta["main"] and
            meta["appium"]["driverName"] == "uiautomator2" and
            meta["appium"]["mainClass"] == "AndroidUiautomator2Driver" and
            meta["appium"]["automationName"] == "UiAutomator2", "Unsupported Appium driver")
    index = (driver / ENTRY).read_text(encoding="utf-8")
    require(MARKER not in index and "AndroidUiautomator2Driver" in index and
            not (driver / ENTRY.with_name("index.original.js")).exists(), "Unexpected or patched entry")
    packages = (driver / PACKAGES).read_text(encoding="utf-8")
    require(packages.count(OLD_PACKAGE) == 1 and
            re.search(r"export const SERVER_PACKAGE_ID\s*=\s*['\"]io\.appium\.uiautomator2\.server['\"]", packages)
            and '${SERVER_PACKAGE_ID}.test' in packages, "Unexpected UiAutomator2 package constants")
    core = (driver / PACKAGES.with_name("core.js")).read_text(encoding="utf-8")
    session = (driver / PACKAGES.with_name("session.js")).read_text(encoding="utf-8")
    require(all(token in core for token in ("export const INSTRUMENTATION_TARGET",
            "${SERVER_TEST_PACKAGE_ID}/androidx.test.runner.AndroidJUnitRunner",
            "cleanupAutomationLeftovers", "this.jwproxy.command(", "firstMatch: [caps]")) and
            all(token in session for token in ("appPackage", "skipServerInstallation",
            "uiautomator2.startSession(capsWithSessionInfo)", "6790")), "Unexpected server startup code")
    return meta


def copy_modules(source, target, driver, allowed):
    """Rebase npm-local links. External links must point to named approved dependencies."""
    src_mod = source / "node_modules"
    dst_mod = target / "node_modules"
    dst_pkg = dst_mod / NAME
    roots = [(driver, dst_pkg), (src_mod, dst_mod)]

    def copy(path, out):
        info = path.lstat()
        if path.is_symlink():
            dest = path.resolve(strict=True)
            for old, new in roots:
                if dest.is_relative_to(old):
                    out.symlink_to(os.path.relpath(new / dest.relative_to(old), out.parent))
                    break
            else:
                require(any(dest.is_relative_to(root) for root in allowed),
                        "External link needs an approved --dependency-root")
                out.symlink_to(dest)
        elif stat.S_ISDIR(info.st_mode):
            out.mkdir(mode=0o700)
            for child in path.iterdir():
                if child.name == ".cache" or (path == src_mod and child.name == NAME):
                    continue
                copy(child, out / child.name)
        else:
            require(stat.S_ISREG(info.st_mode), "Special file in source")
            shutil.copyfile(path, out)
            out.chmod(0o700 if info.st_mode & 0o111 else 0o600)

    copy(src_mod, dst_mod)
    copy(driver, dst_pkg)
    return dst_pkg


def prepare(source, output, *, driver=None, dependency_roots=()):
    source = Path(source).resolve(strict=True)
    output = Path(output)
    require(not output.is_symlink() and not output.exists(), "Need a new Appium home")
    target = output.parent.resolve(strict=True) / output.name
    modules = source / "node_modules"
    require(modules.is_dir() and not modules.is_symlink(), "Expected a dedicated npm home")
    package = (modules / NAME).resolve(strict=True)
    if driver is not None:
        require(Path(driver).resolve(strict=True) == package / ENTRY, "Driver path mismatch")
    else:
        require(package == modules / NAME, "Linked driver requires the exact --driver entry")
    allowed = tuple(Path(p).resolve(strict=True) for p in dependency_roots)
    require(all(p.is_dir() and p != p.parent for p in allowed), "Bad dependency root")
    require(all(not target.is_relative_to(root) for root in (source, package, *allowed)),
            "Output must be separate from the source and dependencies")
    meta = check_release(package)
    target.mkdir(mode=0o700)
    try:
        pkg = copy_modules(source, target, package, allowed)
        check_release(pkg)
        entry = pkg / ENTRY
        original = entry.with_name("index.original.js")
        require(not original.is_symlink(), "Original filename in use")
        entry.rename(original)
        entry.write_bytes((HERE / "entry.mjs").read_bytes())
        constants = pkg / PACKAGES
        constants.write_bytes(constants.read_bytes().replace(OLD_PACKAGE.encode(), SERVER.encode()))
        # Appium 3.9.0 Manifest.addExtensionFromPackage (schema 4). JSON is a
        # YAML subset. Do not copy the source cache or old absolute installPath.
        info = dict(meta["appium"])
        name = info.pop("driverName")
        info.update(pkgName=NAME, version=meta["version"], installType="npm",
                    installSpec=NAME + "@" + meta["version"], installPath=str(pkg),
                    appiumVersion=meta["peerDependencies"]["appium"])
        manifest = dict(schemaRev=4, plugins={}, drivers={name: info})
        cache = target / CACHE
        cache.parent.mkdir(parents=True, mode=0o700)
        cache.write_text(json.dumps(manifest, ensure_ascii=False) + "\n", encoding="utf-8")
        root = dict(name="atw-paired-capture", version="1.0.0", private=True,
                    dependencies={NAME: meta["version"]})
        (target / "package.json").write_text(json.dumps(root) + "\n", encoding="utf-8")
        for parent, dirs, files in os.walk(target):
            for name in dirs + files:
                path = Path(parent) / name
                if path.is_symlink():
                    real = path.resolve(strict=True)
                    require(any(real.is_relative_to(root) for root in (target, *allowed)),
                            "External link in output")
        return entry
    except BaseException:
        shutil.rmtree(target)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--driver", type=Path, help="Exact approved build/lib/index.js for a linked driver")
    parser.add_argument("--dependency-root", type=Path, action="append", default=[],
                        help="Approved read-only external dependency directory (repeatable)")
    args = parser.parse_args()
    prepare(args.source, args.output, driver=args.driver, dependency_roots=args.dependency_root)
    print("Prepared isolated UiAutomator2 driver 8.7.3")


if __name__ == "__main__":
    main()
