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


@dataclass(frozen=True,slots=True)
class _RunChoice(_Nomination):
    def _consume(self):
        self.pending()
        object.__setattr__(self,'used',True)


@contextmanager
def bound_run(serial,lease,prepared,limit):
    # Only the internal verifier's result reaches this interface. Pre-arm
    # the independent identity, transport and terminal sources *before* LA.
    if not callable(getattr(prepared,'reserve_run',None)):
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
        sources=stack.enter_context(prepared.reserve_run(lease))
        if not callable(getattr(sources,'bind_selected',None)) or not callable(getattr(sources,'check_ready',None)):
            raise ValueError('driver_run_sources_unavailable')
        sources.check_ready()
        from . import _mac_attended as native
        if not callable(getattr(native,'perform_run_resource',None)):
            raise ValueError('driver_run_native_unavailable')
        sid=native.console_session()
        if type(sid)!=int or sid<0:raise ValueError('resource_console_unavailable')
        end=time.monotonic()+limit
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
        with _selected_scope(serial,lease,sources,live,end) as check:
            yield check


@contextmanager
def _selected_scope(serial,lease,sources,live,end):
    with ExitStack() as stack:
        sock,reply,guard,_=stack.enter_context(retained_selection(serial,live,lambda _:None,end))
        tid=reply.get('transport_id')
        if reply.get('reply')!='OKAY' or type(tid)!=int or not 0<tid<2**64:
            raise ValueError('resource_transport_unconfirmed')
        guard();live()
        # The provider must independently constrain the driver's own ADB I/O
        # to this selection, verify the installed helpers and arm terminal
        # observation. Holding a second ADB socket alone cannot do this.
        witness=stack.enter_context(sources.bind_selected(lease,sock,tid))
        if not all(callable(getattr(witness,k,None)) for k in ('check','terminal_receipt')):
            raise ValueError('driver_run_binding_unverified')
        active=True
        def check():
            if not active:raise ValueError('driver_run_binding_released')
            live();guard();witness.check();guard();live()
            if select.select([sock],[],[sock],0)!= ([],[],[]):
                raise ValueError('driver_run_selection_changed')
        try:
            check()
            def terminal(runtime,session,exchange):
                check()
                receipt=witness.terminal_receipt(lease,runtime,session,exchange)
                check()
                return receipt
            yield check,terminal
        finally:active=False
