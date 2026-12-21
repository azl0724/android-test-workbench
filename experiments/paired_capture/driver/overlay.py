"""Prepare a separate Appium 3.9.0 home from a verified 8.7.3 installation.

Only prepares files and approved peer links. Never invokes npm, adb, node,
Appium or an installer.
"""
import argparse
from hashlib import sha256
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
POLICY = ENTRY.parent / "workbench-policy.js"
# Reviewed Mac guard and scripts/policy_caps.mjs at d0395c0f2ae3356c39494101ef857c9ce208d69c.
# This exact pair preserves the existing safety switches and requires skipServerInstallation.
OLD_GUARD = "03e01a1ce24c7ca1ebf67308b01e99d60b24feba340fb284ee866732e35ca262"
PAIRED_GUARD = "8882aa0061f7063ec3bbccb486991b4417e7dec297bd71eb10109b25eed7dde4"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def link_appium_peer(path, allowed, target, pkg):
    """Link a peer from the separately approved inventory, never alter its tree."""
    peer = Path(path).resolve(strict=True)
    require(peer.is_dir() and any(peer.is_relative_to(root) for root in allowed),
            "Appium peer needs an approved --dependency-root")
    for name in ("package.json", "build/lib/main.js", "driver.js", "support.js"):
        file = peer / name
        require(file.is_file() and file.resolve(strict=True) == file,
                "Unexpected Appium peer file")
    meta = json.loads((peer / "package.json").read_bytes())
    require(meta.get("name") == "appium" and meta.get("version") == "3.9.0" and
            meta.get("main") == "./build/lib/main.js", "Unsupported Appium peer")
    # Reject any closer module that would redirect a driver import, including
    # in the approved driver/node_modules tree, which is never writable here.
    for parent in (pkg, pkg / "build", pkg / ENTRY.parent, pkg / PACKAGES.parent):
        nearer = parent / "node_modules/appium"
        if nearer.exists() or nearer.is_symlink():
            require(nearer.resolve(strict=True) == peer, "Conflicting Appium peer")
    link = target / "node_modules/appium"
    if link.is_symlink():
        require(link.resolve(strict=True) == peer, "Conflicting Appium peer")
    else:
        require(not link.exists(), "Conflicting Appium peer")
        link.symlink_to(peer, target_is_directory=True)


def update_policy_copy(pkg, profile):
    """Permit only the reviewed transition in a freshly copied, regular file."""
    guard = pkg / POLICY
    profile = Path(profile)
    require(guard.is_file() and guard.resolve(strict=True) == guard and
            sha256(guard.read_bytes()).hexdigest() == OLD_GUARD, "Unexpected installed policy")
    require(profile.is_file() and not profile.is_symlink(), "Expected a regular policy profile")
    data = profile.read_bytes()
    require(sha256(data).hexdigest() == PAIRED_GUARD, "Unexpected paired policy")
    guard.write_bytes(data)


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


def prepare(source, output, *, driver=None, dependency_roots=(), appium_peer=None, policy_profile=None):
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
        if appium_peer is not None:
            link_appium_peer(appium_peer, allowed, target, pkg)
        if policy_profile is not None:
            update_policy_copy(pkg, policy_profile)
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
    parser.add_argument("--appium-peer", type=Path,
                        help="Approved Appium 3.9.0 package directory under a dependency root")
    parser.add_argument("--policy-profile", type=Path, nargs="?",
                        const=HERE.parents[2] / "scripts/policy_caps.mjs",
                        help="Upgrade the exact older Mac guard using pinned scripts/policy_caps.mjs")
    args = parser.parse_args()
    prepare(args.source, args.output, driver=args.driver, dependency_roots=args.dependency_root,
            appium_peer=args.appium_peer, policy_profile=args.policy_profile)
    print("Prepared isolated UiAutomator2 driver 8.7.3")


if __name__ == "__main__":
    main()
