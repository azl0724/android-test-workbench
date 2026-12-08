"""In-process candidate. No external authenticator process or receipt file."""
import hashlib
from dataclasses import dataclass,field
import re
import threading
import time

from .identity_observation import ReadBinding,collect_identity


@dataclass(frozen=True,slots=True)
class _Prepared:
    """Stack-local operation, valid only while the trusted channel and flock live."""
    serial: str
    binding: ReadBinding
    channel: object
    stable: object
    deadline: float
    owner: int=field(default_factory=threading.get_ident,init=False)
    used: bool=field(default=False,init=False)

    def __post_init__(self):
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
        self.stable()
        if time.monotonic()>=self.deadline:raise ValueError('identity_deadline')
        if self.channel.binding()!=self.binding:raise ValueError('identity_binding_changed')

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
            return self.channel.read_fixed_identity(expected,self.deadline)
        return collect_identity(self.binding,current_binding=self.channel.binding,fixed_reader=dispatch)


def attend(serial,binding,channel,stable,deadline):
    operation=_Prepared(serial,binding,channel,stable,deadline)
    operation.check()
    try:
        from . import _mac_attended
    except ImportError:
        raise ValueError('attended_native_reader_unavailable') from None
    try:
        return _mac_attended.perform(operation)
    finally:
        object.__setattr__(operation,'used',True)
