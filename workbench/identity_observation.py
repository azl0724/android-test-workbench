"""Recipient contract for an already authenticated, read-only Android adapter.

No CLI/provider registration, transport discovery, app launch, lease transition
or grant issuance. Never call this on profile JSON. A caller must first verify
authority for *identity* (not the older presence-only grant), and hold the
original recovery lock across collection. Revalidation is not a send gate:
the authenticated adapter owns transport revocation at dispatch.
"""
from dataclasses import dataclass
import re

from .reader_config import PACKAGE


@dataclass(frozen=True)
class ReadBinding:
    resource: str
    recovery_generation: str
    service_generation: str
    transport: int
    user: int


@dataclass(frozen=True,slots=True)
class MissingLauncherLabel:
    package: str
    activity: str
    version_name: str
    version_code: int


def validate_binding(binding):
    if (type(binding) is not ReadBinding or
            not all(type(v) is str and re.fullmatch('[a-f0-9]{64}',v)
                    for v in (binding.resource,binding.recovery_generation,binding.service_generation)) or
            type(binding.transport) is not int or not 0 < binding.transport < 2**64 or
            type(binding.user) is not int or not 0 <= binding.user < 2**31):
        raise ValueError('identity_binding_invalid')
    return binding


def collect_identity(binding, *, current_binding, fixed_reader):
    """Only a typed missing-label sample may omit that one field."""
    validate_binding(binding)
    def verify_current():
        candidate=current_binding()
        try:validate_binding(candidate)
        except ValueError:raise ValueError('identity_binding_changed') from None
        if candidate!=binding:raise ValueError('identity_binding_changed')
    verify_current()
    result=fixed_reader(binding)
    verify_current()
    missing=type(result) is MissingLauncherLabel
    if missing:
        result=dict(package=result.package,activity=result.activity,version_name=result.version_name,
                    version_code=result.version_code,launcher_label=None)
    fields={'package','activity','launcher_label','version_name','version_code'}
    if type(result) is not dict or set(result)!=fields or result['package']!=PACKAGE:
        raise ValueError('identity_target_or_fields')
    activity=result['activity']
    if type(activity) is not str or activity=='null' or len(activity)>512 or not re.fullmatch(
            r'(?:\.?[A-Za-z_$][A-Za-z0-9_$]*)(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*', activity):
        raise ValueError('identity_component')
    for field in ('launcher_label','version_name'):
        if missing and field=='launcher_label':continue
        value=result[field]
        if type(value) is not str or value.strip() in ('','null') or len(value)>256 or not value.isprintable():
            raise ValueError('identity_text_unconfirmed')
    if type(result['version_code']) is not int or not 0 <= result['version_code'] < 2**63:
        raise ValueError('identity_version_code')
    return dict(result)
