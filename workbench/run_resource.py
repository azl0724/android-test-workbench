"""Scoped handoff for a prepared protected run. No profile-supplied provider."""
from contextlib import ExitStack,contextmanager
from dataclasses import dataclass
import hashlib
import re
import select
import subprocess
import threading
import time
from .resource_nomination import _Nomination
from .transport_selection import retained_selection
from .run_provider_channel import RunProviderChannel
from .local_run_provider import Preparation, serve_run
from .run_helper_builds import observe_builds
from .run_selection_watch import watch_selection
from .owned_adb import host_owner
from .helper_admission import verify_preinstalled_helpers
from .ui_profile import owned_adb_options


@dataclass(frozen=True,slots=True)
class _RunChoice(_Nomination):
    def _consume(self):
        self.pending()
        object.__setattr__(self,'used',True)


@contextmanager
def bound_run(serial,lease,prepared,limit,platform_tools,capabilities,*,runtime,authorization,scratch,
              absolute_end=None):
    # Only the internal verifier's result reaches this interface. Pre-arm
    # the independent identity, transport and terminal sources *before* LA.
    end=time.monotonic()+limit
    if absolute_end is not None:
        end=min(end,absolute_end)
        if time.monotonic()>=end:
            raise ValueError('driver_run_provider_deadline')
    if type(prepared) not in (Preparation,RunProviderChannel):
        raise ValueError('driver_run_coordinator_unavailable')
    if type(authorization) is not str or not authorization.strip():
        raise ValueError('helper_observation_binding')
    key=lease.verification_key
    if (type(serial)!=str or not re.fullmatch(r'[A-Za-z0-9_.:\[\]-]{1,128}',serial)
            or lease.key!=hashlib.sha256(serial.encode()).hexdigest()
            or type(key)!=str or not key):
        raise ValueError('driver_run_resource_mismatch')
    def stable():
        if not lease.acquired or lease.finished or lease.verification_key!=key:
            raise ValueError('driver_run_lease_changed')
        lease.check_station()
    stable()
    with ExitStack() as stack:
        if type(prepared) is Preparation:
            if prepared.grant!=authorization:
                raise ValueError('helper_authority_binding')
            prepared=stack.enter_context(serve_run(prepared,lease,end))
        stack.callback(prepared.sock.close)
        from .station_deployment import _Deployment, CLEANUP_SECONDS
        from .first_site import Site
        coordinator=getattr(prepared,'coordinator',None)
        local=coordinator and type(getattr(coordinator.plan.station,'host',None)) is Site
        business=end-CLEANUP_SECONDS if local or absolute_end is not None else end
        if time.monotonic()>=business:
            raise ValueError('driver_run_provider_deadline')
        def reserve():
            nonlocal end,business
            # The reservation binds the total lifetime (including teardown).
            # Site.reserve independently caps issuance at the business edge.
            if time.monotonic()>=business:
                raise ValueError('driver_run_provider_deadline')
            start=dict(startup_end=business) if local else {}
            stack.enter_context(prepared.phase('reserve',{'resource':lease.key,'lease':key},'release',end,**start))
            if local:
                end=min(end,coordinator.lifetime)
                business=end-CLEANUP_SECONDS
            prepared.exchange('ready',{},business)
            if (coordinator and type(coordinator.plan.station) is _Deployment
                    and coordinator.plan.station.observed_caps
                    and not callable(getattr(coordinator.ticket,'observe_android',None))):
                raise ValueError('driver_android_observer_unavailable')
        if not local:reserve()
        from . import _mac_attended as native
        if not callable(getattr(native,'perform_run_resource',None)):
            raise ValueError('driver_run_native_unavailable')
        sid=native.console_session()
        if type(sid)!=int or sid<0:raise ValueError('resource_console_unavailable')
        choice=_RunChoice(serial,stable,native.console_session,sid,min(business,time.monotonic()+25),threading.get_ident())
        choice.pending()
        native.perform_run_resource(choice)
        choice.check()
        if not choice.used:raise ValueError('driver_run_resource_not_confirmed')
        def live():
            stable()
            if threading.get_ident()!=choice.thread or time.monotonic()>=end:
                raise ValueError('driver_run_binding_expired')
            current=native.console_session()
            if type(current)!=int or current!=sid:raise ValueError('resource_console_changed')
        live()
        if local:
            reserve()
            live()
        reader=stack.enter_context(runtime.measurement_runtime(business,scratch))
        live()
        sealed=_peer_protocol(prepared)
        launch={} if business==end else dict(startup_end=business)
        if sealed and coordinator and type(coordinator.plan.station) is _Deployment:
            from .local_operator import Transfer, selected
            if selected(coordinator.plan.station.grant):
                launch['operator']=Transfer(coordinator,serial,business)
                if local:
                    from .local_first import check_forwards
                    def current():
                        live()
                        launch['operator'].current(lease,business)
                    check_forwards(serial,capabilities['appium:systemPort'],business,current)
        with host_owner(lease,platform_tools,end,sealed=sealed,**launch) as endpoint:
            if sealed:
                from .owned_adb import _Endpoint
                if type(endpoint) is not _Endpoint or endpoint.sealed is not True:
                    raise ValueError('owned_adb_sealed_required')
            options={} if sealed else owned_adb_options(endpoint.address)
            if {'appium:adbPort','appium:remoteAdbHost','appium:suppressKillServer'} & capabilities.keys():
                raise ValueError('driver_endpoint_override')
            with _selected_scope(serial,lease,prepared,live,end,endpoint=endpoint,runtime=reader,
                                 authorization=authorization,startup_end=business) as binding:
                binding[0](business)
                if sealed != (binding[1].bridge is not None):
                    raise ValueError('driver_peer_unverified')
                from .driver_runtime import require_owned_downstream
                bridge=binding[1].bridge
                station=bridge.owner.plan.station if bridge else None
                if sealed and type(station) is _Deployment and station.observed_caps:
                    from .router_witness import RouterWitness
                    bridge.owner.router=RouterWitness(stack,bridge)
                    require_owned_downstream(runtime,capabilities,business,bridge=bridge,reader=reader)
                else:
                    require_owned_downstream(runtime,{**capabilities,**options},business)
                binding[0](business)
                capabilities.update(options)
                yield binding


def _peer_protocol(channel):
    if type(channel) is not RunProviderChannel or not hasattr(channel,'coordinator'):
        return False
    ticket=channel.coordinator.ticket
    keys=('peer_instance','owns_peer')
    if not any(hasattr(ticket,k) for k in keys):
        return False
    if not all(callable(getattr(ticket,k,None)) for k in keys):
        raise ValueError('driver_peer_unverified')
    return True


@contextmanager
def _selected_scope(serial,lease,sources,live,end,*,endpoint=None,runtime=None,authorization=None,startup_end=None):
    start=end if startup_end is None else min(end,startup_end)
    startup={} if start==end else dict(startup_end=start)
    with ExitStack() as stack:
        from .station_runtime import IssuedTicket
        owner=getattr(sources,'coordinator',None)
        ticket=getattr(owner,'ticket',None)
        if type(ticket) is IssuedTicket:
            if owner.authority is not ticket.generation or owner.state!='ready':
                raise ValueError('driver_station_binding')
            selection=ticket.selection(endpoint,lease,serial,live,end,**startup)
        else:
            selection = (endpoint.selection(serial,live,start) if endpoint is not None else
                         retained_selection(serial,live,lambda _:None,start))
        sock,reply,guard,_=stack.enter_context(selection)
        tid=reply.get('transport_id')
        if reply.get('reply')!='OKAY' or type(tid)!=int or not 0<tid<2**64:
            raise ValueError('resource_transport_unconfirmed')
        guard();live()
        witness=stack.enter_context(watch_selection(lease,sock,tid,end,**startup))
        if type(sources) is RunProviderChannel and hasattr(sources,'coordinator'):
            sources.coordinator.attach(endpoint,sock,tid,guard,**startup)
        # The provider must independently constrain the driver's own ADB I/O
        # to this selection, verify the installed helpers and arm terminal
        # observation. Holding a second ADB socket alone cannot do this.
        peer=endpoint.address if endpoint is not None else sock.getpeername()
        stack.enter_context(sources.phase('bind',dict(transport=tid,local=list(sock.getsockname()),
                                                     peer=peer),'unbind',end,**startup))
        active=True
        measurement=None
        def check(send_end=None):
            try:
                return checked(send_end)
            except BaseException:
                if type(ticket) is IssuedTicket:
                    ticket.bootstrap.stop()
                raise

        def checked(send_end=None):
            if not active:raise ValueError('driver_run_binding_released')
            limit=end if send_end is None else min(end,send_end)
            def identity():
                if time.monotonic()>=limit:
                    raise ValueError('driver_run_provider_deadline')
                try:
                    guard(limit)
                except (TimeoutError,subprocess.TimeoutExpired) as exc:
                    raise ValueError('driver_run_provider_deadline') from exc
                except ValueError as exc:
                    if str(exc)=='guest_read_deadline':
                        raise ValueError('driver_run_provider_deadline') from exc
                    raise
            live();identity()
            sources.exchange('check',{},limit)
            identity();live()
            if select.select([sock],[],[sock],0)!= ([],[],[]):
                raise ValueError('driver_run_selection_changed')
            witness(limit)
            if measurement is not None:
                measurement.validate(limit)
            # The send mutex may still be contended after this witness check.
            return limit
        if type(sources) is RunProviderChannel and hasattr(sources,'coordinator'):
            check.commit=sources.coordinator.commit
            check.permission=sources.coordinator.permission
        try:
            check(start)
            # Additional build veto only. The coordinator's downstream
            # transport binding and independent terminal source remain required.
            options={} if endpoint is None else {'endpoint':endpoint}
            if runtime is not None:
                options['runtime']=runtime
            if authorization is not None:
                from .deployment_identity import selected_identity
                final=selected_identity(sources,start)
                if final is not None:
                    options['deployment']=final
            def measure(limit):
                return observe_builds(serial,lease,sock,tid,check,limit,**options)
            if authorization is not None:
                measurement=verify_preinstalled_helpers(sources,lease=lease,authorization=authorization,
                    endpoint=endpoint,transport=tid,check=check,measure=measure,end=start)
            else:
                measurement=measure(start)
            measurement.handoff()
            check(measurement.deadline)
            from .helper_terminal import SessionWitness
            measurement.handoff()
            terminal=SessionWitness(lease.verification_key,sources,check,end)
            if authorization is not None and _peer_protocol(sources):
                if type(ticket) is IssuedTicket:
                    ticket.prepare_observer(start)
                from .peer_bridge import PeerBridge
                terminal.bridge=PeerBridge(sources.coordinator,serial,check,end)
            yield check,terminal
        finally:active=False
