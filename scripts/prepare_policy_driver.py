"""Build an isolated policy-preserving UiAutomator2 candidate; never touch devices.

This is a local derivative, not an official Appium release or admission certificate.
Source inputs stay intact. Exact input hashes and every output edit are recorded.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil


INPUTS = {
    "lib/constraints.ts": "872ae23fcdaa3ebcc77fd5a22b9599c03ad0e3e4ce38c8a2431d83135f222dee",
    "lib/uiautomator2-server/session.ts": "c6c273b9fba39dbbf5c7ea3485a8dcc502febcf5edc383899f6c4b24e62901db",
    "lib/driver.ts": "e98dfa856321b128f23eefd0194a8b19728b4c6c22d5db3fde8bb95e4234d3f7",
    "build/lib/constraints.js": "c4a182f982e430d9a58454bcdd0c7c6a9ea6a5caf58f3fd2649fc5bdfc39d08f",
    "build/lib/uiautomator2-server/session.js": "5912ddf044863340ba87d96e5fdf9dc4b21c79d81f0cd63fe90906640cadc25a",
    "build/lib/driver.js": "543e409a6db597cd621116cbcd75adf81699844695922d8419f1c22d43a6223d",
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError("upstream edit anchor mismatch")
    return text.replace(old, new, 1)


def transform(name, text):
    if "constraints" in name:
        return replace_once(text, "const UIAUTOMATOR2_CONSTRAINTS = {",
                            "const UIAUTOMATOR2_CONSTRAINTS = {\n  preservePlatformPolicy: {isBoolean: true},")
    if "session." in name:
        text = replace_once(text, "if (apiLevel >= 28) {",
                            "if (apiLevel >= 28 && !this.opts.preservePlatformPolicy) {")
        # initDevice also changes mock-location even when skipDeviceInitialization
        # is true. This profile deliberately requests none of those preparations.
        text = replace_once(text, "preflightPromises.push(this.initDevice());",
                            "if (!this.opts.preservePlatformPolicy) { preflightPromises.push(this.initDevice()); }")
        return replace_once(text,
            "await this.requireAdb().addToDeviceIdleWhitelist(SETTINGS_HELPER_ID, SERVER_PACKAGE_ID, SERVER_TEST_PACKAGE_ID);",
            "if (!this.opts.preservePlatformPolicy) { await this.requireAdb().addToDeviceIdleWhitelist(SETTINGS_HELPER_ID, SERVER_PACKAGE_ID, SERVER_TEST_PACKAGE_ID); }")
    text = replace_once(text, "if ((await this.adb.getApiLevel()) >= 28) {",
                        "if (!this.opts.preservePlatformPolicy && (await this.adb.getApiLevel()) >= 28) {")
    text = "import {validatePolicyCaps, boundTerminateApp} from './workbench-policy.js';\n" + text
    text = replace_once(text, "if (await this.mobileIsMediaProjectionRecordingRunning()) {",
                        "if (!this.opts.preservePlatformPolicy && await this.mobileIsMediaProjectionRecordingRunning()) {")
    marker = ("    async createSession(w3cCaps1, w3cCaps2, w3cCaps3, driverData) {" if name.endswith(".js")
              else "    driverData?: DriverData[],\n  ): Promise<any> {")
    return replace_once(text, marker, marker +
        "\n    const policyCaps = validatePolicyCaps(w3cCaps1, w3cCaps2, w3cCaps3);" +
        "\n    this.terminateApp = boundTerminateApp(policyCaps['appium:appPackage']);")


CORE_INPUTS = {
    "lib/uiautomator2-server/core.ts": "df482f9b70af098372a883a10aa68d78c8c62ae244b516f26fcb3bfb86b4d6ce",
    "build/lib/uiautomator2-server/core.js": "9beb2228a89d02d78c5f92622a47a30b45d95c26ad7967550396281f4a21ba47",
}


def guarded_core(name,text):
    # Only on the exact separately hashed core. Replace whole methods, not a
    # swallowed exception inside a try/catch that might continue a retry.
    ts=name.endswith(".ts")
    indent="  " if ts else "    "
    def body(start,end,lines):
        nonlocal text
        left="\n"+indent+start
        right="\n"+indent+end
        if text.count(left)!=1:
            raise ValueError("core method mismatch")
        i=text.index(left)+len(left)
        j=text.index(right,i)
        text=text[:i]+"\n"+"\n".join(indent*2+s for s in lines)+"\n"+indent+"}\n"+text[j:]
    body("async startSession("+("caps: StringRecord): Promise<void> {" if ts else "caps) {"),
         "async deleteSession(",[
        "await startOwned(this, caps);"])
    body("async deleteSession()"+(": Promise<void>" if ts else "")+" {",
         ("private " if ts else "")+"async prepareServerPackage",[
        "await finishOwned(this);"])
    # Remove the standalone SDK spawn/stop helpers as well, so the isolated
    # core has no fallback through the wrapper's mutable process slot.
    prefix="\n"+indent+("private " if ts else "")+"async "
    left=text.index(prefix+"startInstrumentationProcess(")
    right=text.index(prefix+"cleanupAutomationLeftovers(",left)
    text=text[:left]+text[right:]
    body(("private " if ts else "")+"async cleanupAutomationLeftovers("+
         ("strictCleanup: boolean = false): Promise<void> {" if ts else "strictCleanup = false) {"),
         "/**",[
        "if (strictCleanup) throw new Error('route_a_retry_not_owned');",
        "throw new Error('route_a_guest_start_claim_unavailable');"])
    return "import {startOwned, finishOwned} from './owned-peer.js';\n"+text


def build(source, destination, *, route_a=False):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if destination.exists() or destination.is_relative_to(source):
        raise ValueError("use a new destination outside the input package")
    package = json.loads((source / "package.json").read_text())
    if (package.get("name"), package.get("version")) != ("appium-uiautomator2-driver", "8.7.3"):
        raise ValueError("unexpected package identity")
    transformed = {}
    inputs=INPUTS | (CORE_INPUTS if route_a else {})
    for name, expected in inputs.items():
        data = (source / name).read_bytes()
        if digest(data) != expected:
            raise ValueError("upstream input hash mismatch: " + name)
        transformed[name] = (guarded_core if name in CORE_INPUTS else transform)(name,data.decode()).encode()
    # Do not patch, replace or duplicate the previously installed dependency tree.
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns("node_modules"))
    (destination / "node_modules").symlink_to(source / "node_modules", target_is_directory=True)
    for name, data in transformed.items():
        (destination / name).write_bytes(data)
    guard = Path(__file__).with_name("policy_caps.mjs").read_bytes()
    (destination / "build/lib/workbench-policy.js").write_bytes(guard)
    (destination / "lib/workbench-policy.ts").write_bytes(
        guard.replace(b"...envelopes)", b"...envelopes: any[])")
             .replace(b"boundTerminateApp(packageName)", b"boundTerminateApp(packageName: string)")
             .replace(b"async function(appId, options = {})", b"async function(this: any, appId: string, options: any = {})") )
    manifest = dict(schema="uia2-policy-candidate/1", upstream_version="8.7.3",
                    profile="preservePlatformPolicy", device_validation="not_run",
                    admission="not_granted", guard_sha256=digest(guard),
                    edits={name:dict(before=inputs[name], after=digest(data))
                                                      for name, data in transformed.items()})
    if route_a:
        manifest["variant"]="route-a-no-unowned-cleanup"
        peer=Path(__file__).with_name("owned_peer_session.mjs").read_bytes()
        manifest["peer_sha256"]=digest(peer)
        wire=Path(__file__).with_name("owned_peer_wire.mjs").read_bytes()
        manifest["wire_sha256"]=digest(wire)
        routes=Path(__file__).with_name("owned_appium_routes.mjs").read_bytes()
        manifest["routes_sha256"]=digest(routes)
        child=(Path(__file__).resolve().parents[1]/"workbench/owned_appium_child.mjs").read_bytes()
        manifest["host_child_sha256"]=digest(child)
        (destination/"owned-appium-child.mjs").write_bytes(child)
        for base in ("lib","build/lib"):
            (destination/base/"uiautomator2-server/owned-peer.js").write_bytes(peer)
            (destination/base/"uiautomator2-server/owned-wire.js").write_bytes(wire)
            (destination/base/"uiautomator2-server/owned-routes.js").write_bytes(routes)
        (destination/"lib/uiautomator2-server/owned-peer.d.ts").write_text(
            "export function startOwned(server: object, caps: object): Promise<void>;\n"
            "export function finishOwned(server: object): Promise<void>;\n"
            "export function attachOwnedPeer(server: object, owner: object): void;\n"
            "export function ownedProgress(server: object, owner: object): Readonly<{phase:string; began:string|null; recovery:boolean}>;\n")
    (destination / "workbench-policy-build.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--route-a-candidate",action="store_true",help="Build the separate non-admitted lifecycle review variant")
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.output,route_a=args.route_a_candidate), indent=2))
