"""Scoped handoff for a prepared protected run. No profile-supplied provider."""
from contextlib import ExitStack,contextmanager
from dataclasses import dataclass
import hashlib
import re
import select
import threading
import time
from .resource_nomination import _Nomination
from .transport_selection import retained_selection
from .run_provider_channel import RunProviderChannel
from .run_helper_builds import observe_builds
from .run_selection_watch import watch_selection
from .owned_adb import host_owner


@dataclass(frozen=True,slots=True)
class _RunChoice(_Nomination):
    def _consume(self):
        self.pending()
        object.__setattr__(self,'used',True)


@contextmanager
def bound_run(serial,lease,prepared,limit,platform_tools,capabilities,*,runtime):
    # Only the internal verifier's result reaches this interface. Pre-arm
    # the independent identity, transport and terminal sources *before* LA.
    end=time.monotonic()+limit
    if type(prepared) is not RunProviderChannel:
        raise ValueError('driver_run_coordinator_unavailable')
    key=lease.verification_key
    if (type(serial)!=str or not re.fullmatch(r'[A-Za-z0-9_.:\[\]-]{1,128}',serial)
            or lease.key!=hashlib.sha256(serial.encode()).hexdigest()
            or type(key)!=str or not key):
        raise ValueError('driver_run_resource_mismatch')
    def stable():
        if not lease.acquired or lease.finished or lease.verification_key!=key:
            raise ValueError('driver_run_lease_changed')
    stable()
    with ExitStack() as stack:
        stack.callback(prepared.sock.close)
        stack.enter_context(prepared.phase('reserve',{'resource':lease.key,'lease':key},'release',end))
        prepared.exchange('ready',{},end)
        from . import _mac_attended as native
        if not callable(getattr(native,'perform_run_resource',None)):
            raise ValueError('driver_run_native_unavailable')
        sid=native.console_session()
        if type(sid)!=int or sid<0:raise ValueError('resource_console_unavailable')
        choice=_RunChoice(serial,stable,native.console_session,sid,min(end,time.monotonic()+25),threading.get_ident())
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
        with host_owner(lease,platform_tools,end) as endpoint:
            with _selected_scope(serial,lease,prepared,live,end,endpoint=endpoint,runtime=runtime) as binding:
                # Check only internally constructed capabilities. Never let an
                # otherwise valid selection fall through to the driver's 5037.
                # Equality is necessary, not a substitute for provider binding.
                if (capabilities.get('appium:remoteAdbHost'),capabilities.get('appium:adbPort')) != endpoint.address:
                    raise ValueError('driver_downstream_transport_unbound')
                yield binding


@contextmanager
def _selected_scope(serial,lease,sources,live,end,*,endpoint=None,runtime=None):
    with ExitStack() as stack:
        selection = (endpoint.selection(serial,live,end) if endpoint is not None else
                     retained_selection(serial,live,lambda _:None,end))
        sock,reply,guard,_=stack.enter_context(selection)
        tid=reply.get('transport_id')
        if reply.get('reply')!='OKAY' or type(tid)!=int or not 0<tid<2**64:
            raise ValueError('resource_transport_unconfirmed')
        guard();live()
        witness=stack.enter_context(watch_selection(lease,sock,tid,end))
        # The provider must independently constrain the driver's own ADB I/O
        # to this selection, verify the installed helpers and arm terminal
        # observation. Holding a second ADB socket alone cannot do this.
        stack.enter_context(sources.phase('bind',dict(transport=tid,local=sock.getsockname(),
                                                     peer=sock.getpeername()),'unbind',end))
        active=True
        measurement=None
        def check(send_end=None):
            if not active:raise ValueError('driver_run_binding_released')
            limit=end if send_end is None else min(end,send_end)
            live();guard();sources.exchange('check',{},limit);guard();live()
            if select.select([sock],[],[sock],0)!= ([],[],[]):
                raise ValueError('driver_run_selection_changed')
            witness(limit)
            if measurement is not None:
                measurement.validate(limit)
            # The send mutex may still be contended after this witness check.
            return end
        try:
            check()
            # Additional build veto only. The coordinator's downstream
            # transport binding and independent terminal source remain required.
            options={} if endpoint is None else {'endpoint':endpoint}
            if runtime is not None:
                options['runtime']=runtime
            measurement=observe_builds(serial, lease, sock, tid, check, end, **options)
            measurement.handoff()
            check(measurement.deadline)
            def terminal(runtime,session,exchange):
                check()
                receipt=sources.exchange('terminal',dict(endpoint=runtime.url,session=session,exchange=exchange),end)
                check()
                return receipt
            measurement.handoff()
            yield check,terminal
        finally:active=False
