"""Original #7 local nomination only. No transferable authority or guest command."""
import hashlib
import re
import threading
import time
from dataclasses import dataclass
from .guest_baseline import _remaining
from .transport_selection import retained_selection


@dataclass(frozen=True,slots=True)
class _Nomination:
    serial:str
    stable:object
    console:object
    session:int
    deadline:float
    thread:int
    used:bool=False
    observed:bool=False

    def check(self):
        if threading.get_ident()!=self.thread:raise ValueError('resource_thread_changed')
        self.stable()
        current=self.console()
        if type(current)!=int or current!=self.session:raise ValueError('resource_console_changed')
        _remaining(self.deadline)

    def pending(self):
        self.check()
        if self.used:raise ValueError('resource_nomination_consumed')

    def _consume(self):
        # Called by the dedicated LA scope only after the owner saw this target.
        self.pending()
        object.__setattr__(self,'used',True)
        with retained_selection(self.serial,self.check,lambda _:None,self.deadline) as (_,reply,guard,_owner):
            tid=reply.get('transport_id')
            if reply.get('reply')!='OKAY' or type(tid)!=int or not 0<tid<2**64:
                raise ValueError('resource_transport_unconfirmed')
            guard()
            self.check()
            # Observation of this instant only. Do not export a socket, a grant,
            # or a credential that a new lease or business session can reuse.
            object.__setattr__(self,'observed',True)


def observe(serial,key,stable):
    if (type(serial)!=str or not re.fullmatch(r'[A-Za-z0-9_.:\[\]-]{1,128}',serial)
            or hashlib.sha256(serial.encode('ascii')).hexdigest()!=key):
        raise ValueError('resource_selector_mismatch')
    try:from . import _mac_attended as native
    except ImportError:return 'resource_nomination_native_unavailable'
    if not callable(getattr(native,'perform_resource',None)):return 'resource_nomination_native_unavailable'
    sid=native.console_session()
    if type(sid)!=int or sid<0:return 'resource_console_unavailable'
    op=_Nomination(serial,stable,native.console_session,sid,time.monotonic()+25,threading.get_ident())
    try:
        op.pending()
        native.perform_resource(op)
        op.check()
        return 'resource_nomination_observed_not_session_authority' if op.observed else 'resource_nomination_unconfirmed'
    except (ValueError,OSError) as exc:
        return str(exc) if str(exc) in {'resource_console_changed','resource_transport_unconfirmed',
                      'guest_selection_peer_changed','guest_read_deadline','attended_not_authorized',
                      'lease_recovery_generation_changed'} else 'resource_nomination_unconfirmed'
    finally:object.__setattr__(op,'used',True)
