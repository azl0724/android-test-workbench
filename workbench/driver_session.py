"""Internal owned lifecycle; caller validates task/profile and supplies durable journal.

Not a public CLI admission path. See docs/driver-foundation-contract.md.
"""
from contextlib import contextmanager,ExitStack
from pathlib import Path
import threading
import time
from urllib.parse import quote
from .device_lease import DeviceLease
from .driver_runtime import ManagedAppium, verify_code, verify_toolchain
from .ui_http import DeadlineHTTP
from .ui_profile import policy_capabilities
from .lifecycle_evidence import record_final
from .helper_admission import prepare_run_channel
from .guest_baseline import LockedGuestBaseline, bounded_claim
from .helper_terminal import SessionWitness, trusted_receipt, terminal_confirmed

from .station_deployment import CLEANUP_SECONDS, _Deployment, check_task_budget
from .local_run_provider import Preparation
from .observed_trace import ONCE_SCOPE, FIRST_SCOPE


class ProcessDeadline:
    """Stop only our owned server even when the caller is blocked in storage.

    This does not unblock a Python writer or prove Android-side cleanup. The
    lease stays quarantined until the normal lifecycle records that uncertainty.
    """
    def __init__(self, process, seconds):
        self.process=process; self.lock=threading.Lock(); self.expired=False
        self.closed=False; self.generation=0; self.deadline=float('inf'); self.timer=None
        self.shorten(seconds)

    def shorten(self, seconds):
        with self.lock:
            deadline=time.monotonic()+seconds
            if self.closed or deadline >= self.deadline:return
            self.deadline=deadline;self.generation+=1
            if self.timer:self.timer.cancel()
            self.timer=threading.Timer(max(0,deadline-time.monotonic()),self.stop,args=(self.generation,))
            self.timer.daemon=True;self.timer.start()

    def stop(self, generation):
        with self.lock:
            if self.closed or generation!=self.generation:return
            if self.process is not None and self.process.poll() is None:
                self.expired=True
                try:self.process.kill()
                except ProcessLookupError:pass

    def close(self):
        with self.lock:
            self.closed=True
            if self.timer:self.timer.cancel()


def require(value, reason):
    if not value:
        raise ValueError(reason)


ONCE_OPERATIONS = ('session','activate','observe','navigate','back','cleanup')
ONCE_SECONDS, ONCE_REQUESTS = 60, 27
FIRST_OPERATIONS = ('session','observe','cleanup')
# Create, foreground, presentation settings, foreground, inventory, foreground.
FIRST_REQUESTS = 6


def once_intent(profile, limits):
    """Structural binding only. The signed manifest and Owner must match independently."""
    from .station_deployment import _encode, _sha
    from .local_operator import first_grant
    initial = profile.get('operation_scope') == FIRST_SCOPE
    expected = dict(command='run', repeats=1, issue=_sha(_encode(None)), rules=_sha(_encode([])),
                    limits=dict(max_seconds=ONCE_SECONDS, max_actions=FIRST_REQUESTS if initial else ONCE_REQUESTS),
                    exploration=[1,0,0] if initial else [2,1,1])
    require(first_grant(profile.get('authorization_ref')) == initial and
            (profile.get('_initial_only') is True and '_observed_home' not in profile
             and profile.get('home_anchor') == [] and profile.get('navigation') == []
             if initial else profile.get('operation_scope') == ONCE_SCOPE and profile.get('_observed_home') is True
             and '_initial_only' not in profile and len(profile.get('navigation', [])) == 1)
            and profile.get('schema') == 'android-ui-device/1' and profile.get('data_scope') == 'read_only'
            and profile.get('package') == 'com.pengyou.cloneapp'
            and profile.get('allowed_operations') == list(FIRST_OPERATIONS if initial else ONCE_OPERATIONS)
            and 'scroll_grants' not in profile
            and _encode(profile.get('_invocation')) == _encode(expected)
            and _encode(limits) == _encode(expected['limits']), 'driver_once_intent')
    return _sha(_encode(profile))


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
def owned_session(profile, limits, root, journal, *, guest_transport=None):
    """Shared owned lifecycle, independent of DFS versus legacy report consumers.

    Callers first validate their explicit profile. A failed business assertion
    does not taint confirmed cleanup; unknown transport/lifecycle results do.
    """
    from .reader_scratch import ReaderScratch
    with ReaderScratch(root) as scratch:
        with _owned_session(profile, limits, root, journal, guest_transport, scratch) as result:
            scratch.state=result[2]
            yield result


@contextmanager
def _owned_session(profile, limits, root, journal, guest_transport, scratch):
    profile, limits, capabilities = session_inputs(profile, limits)
    intent = None
    if 'operation_scope' in profile:
        require(guest_transport is None, 'driver_once_guest_scope')
        intent = once_intent(profile, limits)
    paths = {k: Path(v) for k, v in profile["runtime"].items()}
    from .first_site import enabled
    prepared=None
    if enabled():
        require(guest_transport is None and profile.get('_initial_only') is True, 'local_first_scope')
        # Match the current operator record before executing any tool from
        # the request's runtime paths. No retry through a different station.
        prepared=prepare_run_channel(profile)
        require(type(prepared) is Preparation, 'local_first_scope')
    # Local code checks precede any resource occupation or device activity.
    verify_code(paths["runtime"], paths["candidate"], paths["node"])
    verify_toolchain(paths["sdk"], paths["java"])
    if guest_transport is None and prepared is None:
        # No resource occupation until the independent station is available.
        prepared=prepare_run_channel(profile)
    managed = type(prepared) is Preparation and type(prepared.station) is _Deployment
    if intent is not None:
        require(managed and prepared.station.final is not None and prepared.station.observed_caps
                and (not profile.get('_initial_only') or
                     (prepared.station.initial_only is True and prepared.station.navigation==()))
                and prepared.station.intent == intent == once_intent(profile, limits),
                'driver_once_station_binding')
    if managed:
        check_task_budget(limits['max_seconds'])
        from .first_site import Site
        if type(getattr(prepared.station,'host',None)) is Site:
            require(profile.get('_initial_only') is True,'local_first_scope')
            prepared.station.host.confirm(profile,prepared.station)
    error = None
    cleanup_errors = []
    def cleanup_failure(phase, exc, reason=None):
        cleanup_errors.append((phase, exc, reason))
    state = {"clean": False}
    if guest_transport is not None:
        baseline_deadline=time.monotonic()+min(5,limits['max_seconds'])
    initial = profile.get('_initial_only') is True
    first = None
    first_end = time.monotonic()+limits['max_seconds'] if initial else None
    if initial and managed and type(getattr(prepared.station,'host',None)) is Site:
        first_end=min(first_end,prepared.station.host.end)
    with DeviceLease(profile["serial"]) as lease, ExitStack() as bindings:
        if guest_transport is not None:
            # Internal resource coordinator only, never a profile capability.
            # Claim must supply the transport of this serial under this lock.
            claim=bounded_claim(guest_transport,lease,baseline_deadline)
            require(isinstance(claim,tuple) and len(claim)==5,'guest_generation_required')
            serial, claim_key, transport_id, open_socket, generation = claim
            require(serial == profile['serial'] and claim_key == lease.verification_key,
                    'guest_transport_binding')
            baseline = LockedGuestBaseline(lease, serial, transport_id, open_socket,generation=generation)
            facts = baseline.read(baseline_deadline)
            journal.append('guest_baseline', evidence_kind='observation_only', packages=facts)
            require('present_owner_unknown' not in facts.values(), 'guest_preexisting_owner_unknown')
            # Even an empty pidof result is not ownership. Retain all previous
            # mandatory identity checks; no production provider is admitted.
            prepare_run_channel(profile)
            # This read-only integration supplies no causal launch/exit token.
            # Keep it read-only even if the separate identity gate later opens.
            raise ValueError('guest_launch_ownership_unverified')
        check_resource=None
        run_terminal=None
        http = None
        session = None
        create_attempted = False
        cleanup_confirmed = False
        terminal_verified = False
        watchdog = None
        runtime = ManagedAppium(**paths, directory=root / "runtime-private")
        if initial:
            from .local_first import LocalFirstSession
            first = bindings.enter_context(LocalFirstSession(
                profile, limits, lease, intent, first_end).reserve())
        if profile['package']=='com.pengyou.cloneapp':
            from .run_resource import bound_run
            check_resource,run_terminal=bindings.enter_context(bound_run(
                profile['serial'],lease,prepared,limits['max_seconds'],paths['sdk']/'platform-tools',
                capabilities, runtime=runtime, authorization=profile.get('authorization_ref'), scratch=scratch,
                **({'absolute_end':first_end} if initial else {})))
        binding_uncertain=False
        try:
            if managed:
                require(isinstance(run_terminal, SessionWitness) and
                        time.monotonic()+CLEANUP_SECONDS < run_terminal.end,
                        'driver_owner_cleanup_window')
            if profile.get('_observed_home') is True or profile.get('_initial_only') is True:
                binding_uncertain=True
                require(isinstance(run_terminal,SessionWitness) and run_terminal.bridge is not None
                        and runtime.detached is not None,'driver_observed_binding_missing')
            with runtime:
                if initial:
                    from .guest_baseline import _remaining
                    business_end=run_terminal.end-CLEANUP_SECONDS
                    _remaining(business_end)
                    runtime.verify_live(end=business_end)
                    _remaining(business_end)
                else:
                    runtime.verify_live()
                if check_resource:
                    binding_uncertain=True
                    if initial:
                        check_resource(business_end)
                        _remaining(business_end)
                    else:
                        check_resource()
                    binding_uncertain=False
                server_deadline = (run_terminal.end if managed else
                                   time.monotonic()+limits['max_seconds']+CLEANUP_SECONDS)
                http = DeadlineHTTP(runtime.url, journal, limits["max_seconds"], limits["max_actions"],
                                    **({'lifecycle_end': server_deadline} if managed else {}))
                if check_resource:http.resource_guard=check_resource
                if isinstance(run_terminal, SessionWitness):
                    http.peer_bridge = run_terminal.bridge
                    if run_terminal.bridge is not None:
                        http.accepted_peer=runtime.accepted_peer
                watchdog = ProcessDeadline(runtime.process,max(0,server_deadline-time.monotonic()))
                try:
                    if initial:
                        _remaining(business_end)
                    create_attempted = True
                    if first is not None:
                        response = first.create(http, capabilities)
                    else:
                        response = http.request("POST", "/session", {"capabilities": {"alwaysMatch":
                            capabilities,
                            "firstMatch": [{}]}}, category="recovery")
                    value = response.get("value") if isinstance(response, dict) else None
                    require(isinstance(value, dict) and isinstance(value.get("sessionId"), str) and
                            value["sessionId"], "session_identity_missing")
                    binding_uncertain = run_terminal is not None
                    session = "/session/" + quote(value["sessionId"], safe="")
                    if run_terminal is not None:
                        run_terminal.started(runtime, session, http.creation_nonce, http.deadline)
                        binding_uncertain = False
                    yield http, value["sessionId"], state
                except BaseException as exc:
                    error = exc
                finally:
                    watchdog.shorten(CLEANUP_SECONDS)
                    try:
                        if session and not binding_uncertain:
                            response = (first.delete(http, session) if first is not None else
                                        http.request("DELETE", session, category="cleanup", cleanup=True))
                            exchange = http.cleanup_exchange
                            cleanup_confirmed = (response == {"value":None} and
                                isinstance(exchange,tuple) and len(exchange)==4 and
                                exchange[0]==session and type(exchange[3]) is int and exchange[3]==200)
                            require(cleanup_confirmed, 'driver_cleanup_unverified')
                    except BaseException as exc:
                        cleanup_failure('session_delete', exc)
                    finally:
                        try: http.close()
                        except BaseException as exc: cleanup_failure('transport_close', exc)
        except BaseException as exc:
            # Defer rethrow until after the lease context: successful bounded
            # cleanup must not become quarantine merely because a consumer failed.
            if error is None: error = exc
            else: cleanup_failure('runtime_exit', exc)
        finally:
            if watchdog:
                watchdog.close()
                if watchdog.expired and http is not None:
                    http.quarantined=True
                    cleanup_failure('server_shutdown', ValueError('driver_server_shutdown_deadline'),
                                    'driver_server_shutdown_deadline')
            # The owned server has exited before this decision. Never reuse an
            # attempt with unconfirmed create/delete or an unknown dispatch.
            stopped = runtime.process is None or runtime.process.poll() is not None
            no_creation_sent = not create_attempted or (
                session is None and http is not None and http.may_have_sent is False)
            clean = (not binding_uncertain and not cleanup_errors and stopped and not (http and http.quarantined)
                     and (no_creation_sent or cleanup_confirmed))
            if clean and not no_creation_sent:
                try:
                    if check_resource:
                        limit=min(http.cleanup_limit,http.cleanup_deadline,run_terminal.end,
                                  server_deadline if managed else http.deadline)
                        check_resource(limit)
                    binding = dict(owner=lease.verification_key, endpoint=runtime.url, session=session,
                                   exchange=http.cleanup_exchange)
                    receipt=(run_terminal(runtime,session,http.cleanup_exchange,limit) if run_terminal
                             else trusted_receipt(runtime,lease,session))
                    require(terminal_confirmed(receipt, **binding),
                            'driver_helper_terminal_unverified')
                    if check_resource:
                        check_resource(limit)
                        require(time.monotonic()<limit,'driver_run_provider_deadline')
                    terminal_verified = True
                except BaseException as exc:
                    clean = False
                    cleanup_failure('helper_terminal', exc, 'driver_helper_terminal_unverified')
            # Still under DeviceLease. All binding teardowns must finish before
            # the first positive lifecycle/health/lease publication.
            try:bindings.close()
            except BaseException as exc:
                clean=False
                cleanup_failure('resource_binding_exit',exc,'driver_binding_exit_unverified')
            # A successful DELETE and terminal witness do not outrank the
            # persistent lease verdict (including exception unwinding).
            if clean:
                try:
                    lease.finish(cleanup_confirmed=True, transport_quarantined=False,
                                 server_stopped=True, require_clean=True, defer_commit=True)
                except BaseException as exc:
                    clean=False
                    cleanup_failure('lease_finish',exc,'driver_lease_unverified')
                    if hasattr(exc,'lease_restore_error'):
                        cleanup_failure('lease_restore',exc.lease_restore_error,'lease_restore_failed')
            prepared=clean
            try:
                if clean:journal.decision=lease.decision
                journal.append("health", status="finished" if clean else "quarantined")
            except BaseException as exc:
                cleanup_failure('journal_health',exc,'journal_health_failed')
                if clean:
                    try:journal.append("health", status="quarantined")
                    except BaseException as audit:cleanup_failure('quarantine_audit',audit)
                clean=False
            # The formal ledger closes while the lease is still provisional.
            finalize=getattr(type(journal),'finalize',None)
            if finalize is not None:
                for phase,exc in finalize(journal):
                    clean=False
                    cleanup_failure(phase,exc,phase+'_failed')
            try:
                record_final(root,profile,runtime,create_attempted=create_attempted,session=session,http=http,
                             cleanup_confirmed=cleanup_confirmed,no_creation_sent=no_creation_sent,
                             clean=clean,decision=lease.decision if clean else None)
                if clean:lease.commit_finish()
                state["clean"] = clean
            except BaseException as exc:
                cleanup_failure('lifecycle_finalize', exc)
                # An interrupted unlink can have committed. Use the same
                # decision and sync as a fresh opener, before any rollback.
                if clean:
                    try:
                        state['clean']=lease.committed_here()
                    except BaseException as read_error:
                        cleanup_failure('lease_reconcile',read_error)
            if prepared and not state['clean']:
                try:lease.write_state('active',phase='lifecycle_finalize_failed')
                except BaseException as rollback:cleanup_failure('lease_restore',rollback)
    details = [item for _,exc,_ in cleanup_errors for item in getattr(exc,'driver_cleanup_errors',[])]
    details += [dict(phase=phase,type=type(exc).__name__,**({'reason':reason} if reason else {}))
               for phase,exc,reason in cleanup_errors]
    cleanup_status = dict(delete_confirmed=cleanup_confirmed,server_stopped=stopped,
                          delete_accepted=getattr(http,'delete_accepted',False) is True,
                          watchdog_expired=bool(watchdog and watchdog.expired),
                          quarantined=not state['clean'],clean=state['clean'])
    # Report the reconciled verdict, never the provisional lifecycle file.
    if (profile.get('_observed_home') is True or profile.get('_initial_only') is True) and session:
        from .ui_elements import fingerprint
        cleanup_status.update(session=fingerprint(session.split('/')[2]),
                              helper_terminal_verified=terminal_verified)
        state['cleanup_status'] = cleanup_status
    if error is not None:
        error.driver_cleanup_status = cleanup_status
        if cleanup_errors:
            error.driver_cleanup_errors = getattr(error,'driver_cleanup_errors',[])+details
        raise error
    if cleanup_errors:
        error=cleanup_errors[0][1]
        error.driver_cleanup_errors = details
        error.driver_cleanup_status = cleanup_status
        raise error
