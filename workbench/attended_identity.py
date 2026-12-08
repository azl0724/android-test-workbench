"""In-process candidate. No external authenticator process or receipt file."""
import hashlib
from dataclasses import dataclass,field
import re
import threading
import time

from .identity_observation import ReadBinding,collect_identity,validate_binding


@dataclass(frozen=True,slots=True)
class _Prepared:
    """Stack-local operation, valid only while the trusted channel and flock live."""
    serial: str
    binding: ReadBinding
    channel: object
    stable: object
    deadline: float
    console_check: object=None
    owner: int=field(default_factory=threading.get_ident,init=False)
    used: bool=field(default=False,init=False)

    def __post_init__(self):
        validate_binding(self.binding)
        if self.binding.user!=0:raise ValueError('identity_handoff_mismatch')
        if not callable(getattr(self.channel,'read_fixed_identity',None)):
            raise ValueError('identity_fixed_reader_unavailable')
        if (not isinstance(self.serial,str) or not re.fullmatch(r'[A-Za-z0-9_.:\[\]-]{1,128}',self.serial)
                or type(self.binding) is not ReadBinding
                or not all(type(k) is str and re.fullmatch('[a-f0-9]{64}',k)
                           for k in (self.binding.recovery_generation,self.binding.service_generation))
                or type(self.binding.transport) is not int or self.binding.transport<=0
                or type(self.binding.user) is not int or self.binding.user<0
                or hashlib.sha256(self.serial.encode('ascii')).hexdigest()!=self.binding.resource):
            raise ValueError('identity_handoff_mismatch')

    def check(self):
        if self.owner!=threading.get_ident():raise ValueError('identity_binding_changed')
        if not callable(getattr(self.channel,'read_fixed_identity',None)):
            raise ValueError('identity_fixed_reader_unavailable')
        self.stable()
        if time.monotonic()>=self.deadline:raise ValueError('identity_deadline')
        if validate_binding(self.channel.binding())!=self.binding:raise ValueError('identity_binding_changed')
        self.final_check()

    def final_check(self):
        if self.console_check is not None:self.console_check()
        if time.monotonic()>=self.deadline:raise ValueError('identity_deadline')

    def pending(self):
        if self.used:raise ValueError('attended_already_consumed')
        self.check()

    def _consume(self):
        self.check()
        if self.used:raise ValueError('attended_already_consumed')
        object.__setattr__(self,'used',True)
        def dispatch(expected):
            self.check()
            # The channel must also serialize the actual send with revocation;
            # a Python before/after sample alone is not a generation guard.
            return self.channel.read_fixed_identity(expected,self.deadline,self.final_check)
        return collect_identity(self.binding,current_binding=self.channel.binding,fixed_reader=dispatch)


def attend(serial,binding,channel,stable,deadline):
    if not callable(getattr(channel,'read_fixed_identity',None)):
        raise ValueError('identity_fixed_reader_unavailable')
    try:
        from . import _mac_attended
    except ImportError:
        raise ValueError('attended_native_reader_unavailable') from None
    session=_mac_attended.console_session()
    def console():
        if _mac_attended.console_session()!=session:raise ValueError('attended_console_changed')
    operation=_Prepared(serial,binding,channel,stable,deadline,console)
    operation.check()
    try:
        return _mac_attended.perform(operation)
    finally:
        object.__setattr__(operation,'used',True)
