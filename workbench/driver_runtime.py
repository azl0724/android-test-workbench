"""Owned local Appium process with byte-pinned code, not device authorization.

No arbitrary server URL or inherited Node/Appium configuration is admitted.
Device scope, SDK tools, lifecycle and transport budgets remain separate gates.
"""
import hashlib
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from types import SimpleNamespace
from http.client import HTTPConnection
from functools import partial
import json
import os
import re
from pathlib import Path
import secrets
import socket
import stat
import subprocess
import time
import threading
from .lifecycle_evidence import record_start
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler, HTTPHandler, Request


class RuntimeMismatch(ValueError):
    pass


class LoadPending(RuntimeMismatch):
    """A complete startup line may still arrive before the deadline."""


class StatusConnection(HTTPConnection):
    """One prebuilt, bodyless readiness GET. No buffered sendall or write retry."""
    def __init__(self, *args, remaining, **kwargs):
        super().__init__(*args, **kwargs)
        self.remaining = remaining

    def send(self, data):
        if not isinstance(data, bytes) or not data.startswith(b"GET ") or self.sock is not None:
            raise RuntimeMismatch("unexpected_status_write")
        self.timeout = self.remaining(1)
        self.connect()
        self.sock.setblocking(False)
        self.remaining(1)  # Last controllable boundary, after connect and preparation.
        if self.sock.send(data) != len(data):
            raise RuntimeMismatch("incomplete_status_write")
        self.sock.settimeout(self.remaining(1))


class StatusHandler(HTTPHandler):
    def __init__(self, remaining):
        super().__init__()
        self.remaining = remaining

    def http_open(self, req):
        return self.do_open(partial(StatusConnection, remaining=self.remaining), req)


def status_opener(remaining):
    return build_opener(ProxyHandler({}), NoRedirect(), StatusHandler(remaining))


def read_status(response, remaining):
    """urllib's HTTPResponse.read(n) can hide many reads under one old timeout."""
    data = bytearray()
    while response.fp is not None:
        response.fp.raw._sock.settimeout(remaining(1))
        remaining(1)
        chunk = response.read1(min(8192,65537-len(data)))
        if not chunk:
            break
        data.extend(chunk)
        if len(data)>65536:
            raise RuntimeMismatch("runtime_status_size")
    return json.loads(data)["value"]


def require_loaded_driver(startup, home, driver):
    started = home_ok = attempted = source = loaded = listed = False
    for raw in startup.splitlines():
        line = raw.partition("[Appium] ")[2].strip()
        if re.fullmatch(r"Received \S+ - shutting down",line):
            raise RuntimeMismatch("runtime_startup_segment_ended")
        if line.startswith("Welcome to Appium"):
            if started or not re.fullmatch(r"Welcome to Appium v3\.9\.0(?: \(REV [0-9a-fA-F]+\))?", line):
                raise RuntimeMismatch("runtime_startup_segment_conflict")
            started = True
        elif line.startswith("The APPIUM_HOME environment variable:"):
            if not started or home_ok or line != "The APPIUM_HOME environment variable: " + str(home):
                raise RuntimeMismatch("runtime_extension_home_conflict")
            home_ok = True
        elif line.startswith("Attempting to load driver "):
            if not home_ok or attempted or line != "Attempting to load driver uiautomator2...":
                raise RuntimeMismatch("runtime_driver_attempt_conflict")
            attempted = True
        elif line.startswith("Requiring driver at "):
            if source or not attempted or line != "Requiring driver at " + str(driver / "build/lib/index.js"):
                raise RuntimeMismatch("runtime_driver_source_conflict")
            source = True
        elif line.startswith("Could not load driver "):
            raise RuntimeMismatch("runtime_driver_load_failed")
        elif " has been successfully loaded in " in line:
            if not source or loaded or not re.fullmatch(
                    r"AndroidUiautomator2Driver has been successfully loaded in \d+(?:\.\d+)?s", line):
                raise RuntimeMismatch("runtime_driver_success_conflict")
            loaded = True
        elif line.startswith("- uiautomator2@"):
            if listed or not loaded or line != "- uiautomator2@8.7.3 (automationName 'UiAutomator2')":
                raise RuntimeMismatch("runtime_driver_inventory_conflict")
            listed = True
    for ok, name in ((home_ok,'home'),(attempted,'attempt'),(source,'source'),(loaded,'success'),(listed,'inventory')):
        if not ok:
            raise LoadPending("runtime_driver_missing_" + name)


_hash_work=threading.local()


def _hash_checkpoint():
    limit=getattr(_hash_work,'deadline',None)
    if limit is not None and time.monotonic()>=limit:
        raise RuntimeMismatch('guest_read_deadline')


def _hash_timeout(cap):
    limit=getattr(_hash_work,'deadline',None)
    if limit is None:
        return cap
    from .guest_baseline import _remaining
    return min(cap,_remaining(limit))


def digest(path):
    _hash_checkpoint()
    with Path(path).open("rb") as stream:
        return _stream_digest(stream)


def _stream_digest(stream):
    h = hashlib.sha256()
    while True:
        _hash_checkpoint()
        chunk=stream.read(1024 * 1024)
        _hash_checkpoint()
        if not chunk:
            break
        h.update(chunk)
    return h.hexdigest()


def tree_digest(root, external_links=None):
    return _tree_digest(root,external_links)


def _tree_digest(root, external_links=None, *, sdk_inventory=False):
    """Hash every path/type/mode/content; symlinks may target only pinned trees.

    Directory links are not traversed. Their normalized target is bound instead;
    external_links names are independently hashed by verify_code below.
    """
    _hash_checkpoint()
    root = Path(root).resolve(strict=True)
    external_links = external_links or {}
    h = hashlib.sha256()
    def entries():
        for path in root.rglob("*"):
            _hash_checkpoint()
            yield path
    for path in sorted(entries()):
        _hash_checkpoint()
        name = path.relative_to(root).as_posix()
        mode = path.lstat().st_mode
        if sdk_inventory and name=='package.xml':
            if not stat.S_ISREG(mode) or mode & 0o111 or not 0<path.stat().st_size<=65536:
                raise RuntimeMismatch('guest_toolchain_metadata')
            continue
        if stat.S_ISLNK(mode):
            target = path.resolve(strict=True)
            if target.is_relative_to(root):
                value = "internal:" + target.relative_to(root).as_posix()
            elif name in external_links and target == Path(external_links[name]).resolve(strict=True):
                value = "external:" + name
            else:
                raise RuntimeMismatch("runtime_symlink_out_of_scope")
            record = [name, "link", value]
        elif stat.S_ISREG(mode):
            record = [name, "file", mode & 0o111, digest(path)]
        elif stat.S_ISDIR(mode):
            record = [name, "directory"]
        else:
            raise RuntimeMismatch("runtime_special_file")
        h.update((json.dumps(record, separators=(",", ":")) + "\n").encode())
    return h.hexdigest()


def _bundled_helpers(upstream):
    # Exact APKs to which the reviewed signer/version metadata refers.
    # This is never evidence of what's installed or running on a device.
    from .run_helper_builds import _BUILDS
    for build, name in zip(_BUILDS, (
        'appium-uiautomator2-server/apks/appium-uiautomator2-server-v10.7.6.apk',
        'appium-uiautomator2-server/apks/appium-uiautomator2-server-debug-androidTest.apk',
        'io.appium.settings/apks/settings_apk-debug.apk',
    ), strict=True):
        _hash_checkpoint()
        apk=upstream/'node_modules'/name
        if apk.is_symlink() or not apk.is_file() or digest(apk)!=build.sha256:
            raise RuntimeMismatch('runtime_helper_artifact_drift')


def code_identity(runtime, candidate, node):
    _hash_checkpoint()
    runtime, candidate, node = (Path(p).resolve(strict=True) for p in (runtime, candidate, node))
    modules = runtime / "node_modules"
    upstream = modules / "appium-uiautomator2-driver"
    packages = []
    for path, name, version in [(modules / "appium", "appium", "3.9.0"),
                                (upstream, "appium-uiautomator2-driver", "8.7.3"),
                                (candidate, "appium-uiautomator2-driver", "8.7.3")]:
        _hash_checkpoint()
        package = json.loads((path / "package.json").read_text())
        if (package.get("name"), package.get("version")) != (name, version):
            raise RuntimeMismatch("runtime_package_identity")
        packages.append([name, version])
    _bundled_helpers(upstream)
    return dict(schema="workbench-runtime-code/1", packages=packages,
                lock_sha256=digest(runtime / "package-lock.json"), node_sha256=digest(node),
                modules_sha256=tree_digest(modules),
                candidate_sha256=tree_digest(candidate, {"node_modules": upstream / "node_modules"}))


def verify_code(runtime, candidate, node):
    pins = json.loads(Path(__file__).with_name("driver_runtime_pin.json").read_text())
    _hash_checkpoint()
    actual = code_identity(runtime, candidate, node)
    if actual != pins:
        raise RuntimeMismatch("runtime_code_drift")
    return actual


def _verify_reader_core(runtime, root):
    # Additional detached host review input, never an alternative server pin.
    upstream=Path(runtime)/'node_modules/appium-uiautomator2-driver'
    expected='1cef496d138bd72ecc63229489b818cd8ec0ff9cd7f612ab91bcdb9a8f6ec0d8'
    if (root.is_symlink() or not (root/'node_modules').is_symlink() or
            tree_digest(root, {'node_modules': upstream/'node_modules'}) != expected):
        raise RuntimeMismatch('runtime_reader_core_drift')
    return expected


def _verify_before(end, measure, *paths):
    """Only read immutable inputs here. A late worker cannot publish or launch."""
    from .guest_baseline import _remaining
    _remaining(end)
    done=threading.Event()
    failures=[]
    result=[]
    def hash_only():
        try:
            _hash_work.deadline=end
            _remaining(end)
            result.append(measure(*paths))
        except BaseException as exc:
            failures.append(exc)
        finally:
            done.set()
    threading.Thread(target=hash_only,daemon=True).start()
    if not done.wait(_remaining(end)):
        raise RuntimeMismatch('guest_read_deadline')
    _remaining(end)
    if failures:raise failures[0]
    return result[0]


def verify_code_before(runtime,candidate,node,end,*,reader_core=None):
    actual=_verify_before(end,verify_code,runtime,candidate,node)
    if reader_core is not None:
        core=_verify_before(end,_verify_reader_core,runtime,reader_core)
        actual={**actual,'detached_sha256':core}
    return actual


def require_owned_downstream(runtime, capabilities, end, *, bridge=None, reader=None):
    """Exercise the installed policy before server startup, never createSession."""
    from .guest_baseline import _remaining
    from .owned_adb import _POLICY
    verify_code_before(runtime.runtime,runtime.candidate,runtime.node,end)
    policy=runtime.candidate/'build/lib/workbench-policy.js'
    code="""
        import {readFileSync} from 'node:fs';
        import {pathToFileURL} from 'node:url';
        const {validatePolicyCaps}=await import(pathToFileURL(process.argv[1]));
        const caps=JSON.parse(readFileSync(0,'utf8'));
        const check=alwaysMatch=>validatePolicyCaps({alwaysMatch,firstMatch:[{}]});
        const base={...caps};
        for (const key of ['remoteAdbHost','adbPort','suppressKillServer'])
          delete base['appium:'+key];
        check(base);
        try { check(caps); } catch (error) {
          if (error.message!=='policy_profile: unsupported capability') throw error;
          process.exitCode=42;
        }
    """
    command=['/usr/bin/sandbox-exec','-p',_POLICY,str(runtime.node),'--input-type=module',
             '-e',code,str(policy)]
    try:
        result=subprocess.run(command,input=json.dumps(capabilities,allow_nan=False).encode(),
                              env={'LANG':'en_US.UTF-8'},cwd='/',close_fds=True,
                              stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                              timeout=_remaining(end))
    except subprocess.TimeoutExpired:
        raise RuntimeMismatch('driver_policy_deadline') from None
    _remaining(end)
    if result.returncode==42:
        raise RuntimeMismatch('driver_owned_endpoint_policy_unsupported')
    if result.returncode:
        raise RuntimeMismatch('driver_policy_unverified')
    if bridge is not None:
        from .owned_appium_child import admitted
        admitted(runtime,reader,bridge,capabilities,end)
        return
    # Policy acceptance alone does not mediate exec, instrumentation and stop.
    raise RuntimeMismatch('driver_downstream_transport_unbound')


def verify_platform_payload(platform, pin):
    """Verify the physical tree; return measured (installed, payload) digests."""
    _hash_checkpoint()
    root = platform.resolve(strict=True)
    installed = tree_digest(root)
    _hash_checkpoint()
    if installed == pin:
        return installed, installed

    def check(condition, reason):
        if not condition:
            raise RuntimeMismatch(reason)

    payload = _tree_digest(root, sdk_inventory=True)
    _hash_checkpoint()
    check(payload == pin, 'guest_toolchain_pin')
    # Only this root-level record may be external to the pinned payload.
    meta = root/'package.xml'
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(meta, flags), 'rb') as inventory:
        stamp = os.fstat(inventory.fileno())
        check(stat.S_ISREG(stamp.st_mode) and not stamp.st_mode & 0o111
              and 0 < stamp.st_size <= 65536, 'guest_toolchain_metadata')
        raw = inventory.read(65537)
    check(len(raw) == stamp.st_size and b'<!' not in raw and b'\x00' not in raw,
          'guest_toolchain_metadata')
    try:
        xml=ET.fromstring(raw)
        def named(node,name):
            return [child for child in node.iter() if child.tag.split('}')[-1]==name]
        pkg,=named(xml,'localPackage')
        rev,=named(xml,'revision')
        parts=list(rev)
        check(pkg in list(xml) and rev in list(pkg) and not rev.attrib
              and not (rev.text or '').strip() and
              [x.tag for x in parts]==['major','minor','micro'] and
              all(not x.attrib and not len(x) and not (x.tail or '').strip()
                  and re.fullmatch(r'0|[1-9][0-9]*',x.text or '') for x in parts),
              'guest_toolchain_metadata')
        revision='.'.join(x.text for x in parts)
        _hash_checkpoint()
        lines=(root/'source.properties').read_text(encoding='utf-8').splitlines()
        check(pkg.get('path')=='platform-tools' and pkg.get('obsolete')=='false' and
              [s for s in lines if s.strip().startswith('Pkg.Revision')]==['Pkg.Revision='+revision],
              'guest_toolchain_metadata')
    except (ET.ParseError,ValueError,LookupError) as exc:
        raise RuntimeMismatch('guest_toolchain_metadata') from exc
    try:
        result = subprocess.run([
            '/usr/bin/codesign', '--verify', '--strict', '--all-architectures',
            '-R=anchor apple generic and certificate leaf[subject.OU] = "EQHXZ8M8AV" and identifier "adb"',
            str(root/'adb')], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=_hash_timeout(5))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeMismatch('guest_toolchain_signature') from exc
    _hash_checkpoint()
    check(result.returncode == 0, 'guest_toolchain_signature')
    # codesign is an external wait. Reject a stale check or a switched SDK link.
    check(_tree_digest(root, sdk_inventory=True) == payload
          and tree_digest(root) == installed and platform.resolve(strict=True) == root
          and os.path.samestat(stamp, meta.lstat()) and digest(meta) == hashlib.sha256(raw).hexdigest(),
          'guest_toolchain_pin')
    return installed, payload


def toolchain_identity(sdk, java):
    """Bind complete SDK/JDK contents, including executable modes and links.

    SDK component roots may be install-manager links; their resolved contents
    are hashed separately. Nested escapes remain forbidden by tree_digest.
    OS-provided dynamic libraries and an existing ADB server are separate gates.
    """
    _hash_checkpoint()
    sdk, java = (Path(p).resolve(strict=True) for p in (sdk, java))
    components = {"platform-tools", "build-tools", "cmdline-tools", "platforms"}
    if {p.name for p in sdk.iterdir()} != components:
        raise RuntimeMismatch("sdk_layout_drift")
    if not (sdk / "platform-tools/adb").is_file() or not (java / "bin/java").is_file():
        raise RuntimeMismatch("toolchain_entry_missing")
    return dict(schema="workbench-toolchain/1",
                sdk={name: tree_digest(sdk / name) for name in sorted(components)},
                java=tree_digest(java))


def verify_toolchain(sdk, java):
    expected = json.loads(Path(__file__).with_name("driver_toolchain_pin.json").read_text())
    _hash_checkpoint()
    actual = toolchain_identity(sdk, java)
    _hash_checkpoint()
    if actual == expected:
        return actual
    installed, payload = verify_platform_payload(
        Path(sdk)/"platform-tools", expected["sdk"]["platform-tools"])
    compared = {**actual, "sdk": {**actual["sdk"], "platform-tools": payload}}
    if installed != actual["sdk"]["platform-tools"] or compared != expected:
        raise RuntimeMismatch("toolchain_code_drift")
    # Code signature verification can wait. Never publish the pre-wait
    # snapshot if another component or the root layout has since drifted.
    _hash_checkpoint()
    if toolchain_identity(sdk, java) != actual:
        raise RuntimeMismatch("toolchain_code_drift")
    # Preserve the actual installed digest (including inventory) for receipts.
    return actual


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise RuntimeMismatch("runtime_redirect")


def listener_owned(pid, port, timeout=2):
    # Identity comes from the kernel, not an HTTP status document. No device I/O.
    result = subprocess.run(["/usr/sbin/lsof", "-nP", "-iTCP:" + str(port),
                             "-sTCP:LISTEN", "-Fp"], capture_output=True, text=True, timeout=timeout)
    owners = {int(line[1:]) for line in result.stdout.splitlines() if line.startswith("p")}
    return result.returncode == 0 and owners == {pid}


class ManagedAppium:
    """Fresh extension home and loopback server; never attaches to existing service."""
    def __init__(self, runtime, candidate, node, directory, sdk, java, startup_seconds=30):
        self.runtime, self.candidate, self.node = (Path(p).resolve(strict=True) for p in (runtime, candidate, node))
        self.directory = Path(directory).resolve()
        self.sdk, self.java = Path(sdk).resolve(strict=True), Path(java).resolve(strict=True)
        if not 1 <= startup_seconds <= 120:
            raise ValueError("startup deadline")
        self.startup_seconds = startup_seconds
        self.process = None
        self.log = None
        self.url = None
        self.detached = None

    @contextmanager
    def measurement_runtime(self,end,scratch):
        """Build privately from the verified installation; never register this copy."""
        from .guest_baseline import _remaining
        verify_code_before(self.runtime,self.candidate,self.node,end)
        builder=Path(__file__).resolve().parents[1]/'scripts/prepare_policy_driver.py'
        upstream=self.runtime/'node_modules/appium-uiautomator2-driver'
        try:
            core=scratch.create()
            from .station_worker import interpreter
            subprocess.run([interpreter(),'-I','-S','-B',str(builder),'--route-a-candidate',
                            '--source',str(upstream),'--output',str(core)],
                           check=True,cwd='/',env={},stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                           timeout=_remaining(end))
            # The reader repeats both checks at its own dispatch boundary.
            verify_code_before(self.runtime,self.candidate,self.node,end,reader_core=core)
            scratch.seal()
        except (OSError,subprocess.SubprocessError):
            raise RuntimeMismatch('runtime_reader_build') from None
        _remaining(end)
        yield SimpleNamespace(runtime=self.runtime,node=self.node,candidate=self.candidate,
                              reader_core=core)

    def __enter__(self):
        if self.detached is not None:
            return self.detached.__enter__()
        # Verify before creating output, executing code or opening a socket.
        self.identity = verify_code(self.runtime, self.candidate, self.node)
        self.toolchain = verify_toolchain(self.sdk, self.java)
        self.directory.mkdir(parents=True, exist_ok=False, mode=0o700)
        home = self.directory / "appium-home"
        home.mkdir(mode=0o700)
        prefix = self.directory / "npm-global"
        prefix.mkdir(mode=0o700)
        (prefix / "lib").mkdir(mode=0o700)
        (prefix / "lib/node_modules").mkdir(mode=0o700)
        (prefix / "bin").mkdir(mode=0o700)
        npm_configs = {}
        for kind in ("user", "global"):
            config = self.directory / ("npm-" + kind + ".conf")
            fd = os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
            npm_configs[kind] = str(config.resolve())
        self.environment = dict(PATH=os.pathsep.join([str(self.node.parent), str(self.sdk / "platform-tools"),
                                                      str(self.java / "bin"), "/usr/bin", "/bin", "/usr/sbin"]),
                                HOME=str(self.directory.resolve()), TMPDIR=str(self.directory.resolve()),
                                APPIUM_HOME=str(home.resolve()), ANDROID_HOME=str(self.sdk),
                                JAVA_HOME=str(self.java), LANG="en_US.UTF-8",
                                NPM_CONFIG_PREFIX=str(prefix.resolve()),
                                NPM_CONFIG_USERCONFIG=npm_configs["user"],
                                NPM_CONFIG_GLOBALCONFIG=npm_configs["global"])
        command = [str(self.node), str(self.runtime / "node_modules/appium/build/lib/main.js")]
        self.log = (self.directory / "server-private.log").open("xb")
        try:
            with (self.directory / "registration-private.log").open("xb") as registration:
                subprocess.run([*command, "driver", "install", "--source=local", str(self.candidate)],
                               env=self.environment, cwd=self.directory, stdout=registration, stderr=subprocess.STDOUT,
                               timeout=self.startup_seconds, check=True)
            # Registration must not modify the pinned code/dependencies.
            verify_code(self.runtime, self.candidate, self.node)
            verify_toolchain(self.sdk, self.java)
            with socket.socket() as reservation:
                reservation.bind(("127.0.0.1", 0))
                self.port = reservation.getsockname()[1]
            self.base_path = "/workbench-" + secrets.token_hex(16)
            self.process = subprocess.Popen([*command, "--address", "127.0.0.1", "--port", str(self.port),
                "--base-path", self.base_path, "--use-drivers", "uiautomator2", "--log-no-colors"],
                env=self.environment, cwd=self.directory, stdout=self.log, stderr=subprocess.STDOUT)
            self.url = f"http://127.0.0.1:{self.port}{self.base_path}"
            record_start(self.directory,self.process,self.url,self.identity)
            deadline = time.monotonic() + self.startup_seconds
            pending = None
            def remaining(cap):
                left = deadline - time.monotonic()
                if left <= 0:
                    raise pending or RuntimeMismatch("managed_server_startup_timeout")
                return min(cap, left)

            opener = status_opener(remaining)
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    raise RuntimeMismatch("managed_server_exited")
                if listener_owned(self.process.pid, self.port, timeout=remaining(2)):
                    try:
                        request = Request(self.url + "/status")
                        timeout = remaining(1)
                        with opener.open(request, timeout=timeout) as response:
                            if time.monotonic() >= deadline:
                                break
                            value = read_status(response, remaining)
                    except (OSError, ValueError, KeyError):
                        pass
                    else:
                        if value.get("ready") is True and value.get("build", {}).get("version") == "3.9.0":
                            remaining(1)
                            with (self.directory / "server-private.log").open("rb") as startup:
                                remaining(1)
                                block = startup.read(262145)
                            if len(block) > 262144:
                                raise RuntimeMismatch("runtime_startup_log_limit")
                            try:
                                require_loaded_driver(block.rpartition(b"\n")[0].decode(errors="replace"), home, self.candidate)
                            except LoadPending as exc:
                                pending = exc
                            else:
                                if (time.monotonic() < deadline and self.process.poll() is None
                                        and listener_owned(self.process.pid, self.port, timeout=remaining(2))
                                        and time.monotonic() < deadline):
                                    return self
                time.sleep(remaining(0.05))
            raise pending or RuntimeMismatch("managed_server_startup_timeout")
        except BaseException:
            self.close()
            raise

    def verify_live(self, *, end=None):
        from .guest_baseline import _remaining
        if end is not None:
            _remaining(end)
        if not self.process or self.process.poll() is not None:
            raise RuntimeMismatch("managed_server_identity_lost")
        options={} if end is None else {'timeout':min(2,_remaining(end))}
        if not listener_owned(self.process.pid, self.port, **options):
            raise RuntimeMismatch("managed_server_identity_lost")
        if end is None:
            verify_code(self.runtime, self.candidate, self.node)
            verify_toolchain(self.sdk, self.java)
        else:
            _remaining(end)
            verify_code_before(self.runtime,self.candidate,self.node,end)
            _verify_before(end,verify_toolchain,self.sdk,self.java)
            _remaining(end)

    def close(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=1)
        if self.log and not self.log.closed:
            self.log.close()

    def __exit__(self, *args):
        if self.detached is not None:
            return self.detached.__exit__(*args)
        self.close()
