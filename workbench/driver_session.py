"""Internal owned lifecycle; caller validates task/profile and supplies durable journal.

Not a public CLI admission path. See docs/driver-foundation-contract.md.
"""
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote
from .device_lease import DeviceLease
from .driver_runtime import ManagedAppium, verify_code, verify_toolchain
from .ui_http import DeadlineHTTP
from .ui_profile import policy_capabilities
from .lifecycle_evidence import record_final


def require(value, reason):
    if not value:
        raise ValueError(reason)


def session_inputs(profile, limits):
    """Validate/copy caller inputs before code checks, lease, or server startup.

    Structural admission is not task authorization; the caller still owns that
    separate gate. Never let mutable caller dictionaries change admitted caps.
    """
    require(isinstance(profile, dict) and isinstance(limits, dict), "session_input_type")
    seconds, actions = limits.get("max_seconds"), limits.get("max_actions")
    require(type(seconds) in {int, float} and 0 < seconds <= 86400
            and type(actions) is int and 1 <= actions <= 10000, "session_budget")
    runtime = profile.get("runtime")
    require(isinstance(runtime, dict) and set(runtime) == {"runtime", "candidate", "node", "sdk", "java"},
            "session_runtime_fields")
    require(all(isinstance(v, str) and v and "\x00" not in v and Path(v).is_absolute()
                for v in runtime.values()), "session_runtime_path")
    caps = policy_capabilities(profile.get("serial"), profile.get("package"),
                               profile.get("activity"), profile.get("system_port"))
    snapshot = dict(profile, runtime=dict(runtime))
    return snapshot, dict(max_seconds=seconds, max_actions=actions), caps


@contextmanager
def owned_session(profile, limits, root, journal):
    """Shared owned lifecycle, independent of DFS versus legacy report consumers.

    Callers first validate their explicit profile. A failed business assertion
    does not taint confirmed cleanup; unknown transport/lifecycle results do.
    """
    profile, limits, capabilities = session_inputs(profile, limits)
    paths = {k: Path(v) for k, v in profile["runtime"].items()}
    # Local code checks precede any resource occupation or device activity.
    verify_code(paths["runtime"], paths["candidate"], paths["node"])
    verify_toolchain(paths["sdk"], paths["java"])
    error = None
    state = {"clean": False}
    with DeviceLease(profile["serial"]) as lease:
        http = None
        session = None
        create_attempted = False
        cleanup_confirmed = False
        runtime = ManagedAppium(**paths, directory=root / "runtime-private")
        try:
            with runtime:
                runtime.verify_live()
                http = DeadlineHTTP(runtime.url, journal, limits["max_seconds"], limits["max_actions"])
                try:
                    create_attempted = True
                    response = http.request("POST", "/session", {"capabilities": {"alwaysMatch":
                        capabilities,
                        "firstMatch": [{}]}}, category="recovery")
                    value = response.get("value") if isinstance(response, dict) else None
                    require(isinstance(value, dict) and isinstance(value.get("sessionId"), str) and
                            value["sessionId"], "session_identity_missing")
                    session = "/session/" + quote(value["sessionId"], safe="")
                    yield http, value["sessionId"], state
                finally:
                    try:
                        if session:
                            response = http.request("DELETE", session, category="cleanup", cleanup=True)
                            cleanup_confirmed = (isinstance(response, dict) and "value" in response and
                                                 response["value"] is None)
                    finally:
                        http.close()
        except BaseException as exc:
            # Defer rethrow until after the lease context: successful bounded
            # cleanup must not become quarantine merely because a consumer failed.
            error = exc
        finally:
            # The owned server has exited before this decision. Never reuse an
            # attempt with unconfirmed create/delete or an unknown dispatch.
            stopped = runtime.process is None or runtime.process.poll() is not None
            no_creation_sent = not create_attempted or http is not None and http.may_have_sent is False
            clean = stopped and (no_creation_sent or cleanup_confirmed and not (http and http.quarantined))
            state["clean"] = clean
            record_final(root,profile,runtime,create_attempted=create_attempted,session=session,http=http,
                         cleanup_confirmed=cleanup_confirmed,no_creation_sent=no_creation_sent,clean=clean)
            if clean:
                lease.finish(cleanup_confirmed=True, transport_quarantined=False, server_stopped=True)
            journal.append("health", status="finished" if clean else "quarantined")
    if error is not None:
        raise error
