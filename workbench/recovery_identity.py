"""Fixed read operation. No CLI/env/profile supplied sender or fallback.

A production dispatcher must independently authorize the fixed identity scope,
bind its own selected device to the held resource and nonce, and return a
synchronous, deadline-bound channel. Its read method must serialize revocation
with the actual send; exiting the context drains/cancels any outstanding read.
"""
import time
from .identity_observation import ReadBinding,collect_identity
from .reader_config import PACKAGE


def _installed_dispatcher():
    # There is no authenticated dispatcher client provisioned in this build.
    # In particular, the signed presence-only contract is not an identity grant.
    return None


def identity_snapshot(resource, generation, stable, *, attended_serial=None):
    dispatcher=_installed_dispatcher()
    if dispatcher is None and attended_serial is None:
        return {'status':'not_dispatched','reason':'identity_dispatcher_unavailable'}
    deadline=time.monotonic()+(25 if attended_serial is not None else 5)
    def check():
        stable()
        if time.monotonic()>=deadline:
            raise ValueError('identity_deadline')
    channel=None
    try:
        check()
        if dispatcher is None:
            from .retained_identity import open_attended
            # Missing native capability: do not even open the host socket.
            try:from . import _mac_attended
            except ImportError:raise ValueError('attended_native_reader_unavailable') from None
            if not all(callable(getattr(_mac_attended,k,None)) for k in ('perform','console_session')):
                raise ValueError('attended_native_reader_unavailable')
            scope=open_attended(attended_serial,resource,generation,stable,deadline)
        else:scope=dispatcher.open_fixed_identity(resource,generation,PACKAGE,deadline)
        with scope as channel:
            if not callable(getattr(channel,'read_fixed_identity',None)):
                return {'status':'not_dispatched','reason':'identity_fixed_reader_unavailable',
                        'confirmation_requests':0,'guest_sends':0}
            if attended_serial is not None:
                from .attended_identity import require_attended_reader
                try:require_attended_reader(channel)
                except ValueError:
                    return {'status':'not_dispatched','reason':'identity_fixed_reader_unavailable',
                            'confirmation_requests':0,'guest_sends':0}
            def current():
                check()
                return channel.binding()
            binding=current()
            if (type(binding) is not ReadBinding or binding.resource!=resource
                    or binding.recovery_generation!=generation):
                raise ValueError('identity_handoff_mismatch')
            def read(expected):
                check()
                return channel.read_fixed_identity(expected,deadline)
            if attended_serial is None:
                fields=collect_identity(binding,current_binding=current,fixed_reader=read)
            else:
                from .attended_identity import attend
                fields=attend(attended_serial,binding,channel,stable,deadline)
        check()
        if fields['launcher_label'] is None:
            return {'status':'partially_observed','reason':'identity_partial_launcher_label_unavailable',
                    'fields':fields,'unavailable_fields':['launcher_label']}
        return {'status':'observed','fields':fields}
    except (ValueError,OSError,TimeoutError) as exc:
        # Unconfirmed !== not dispatched. Never report exception payloads,
        # arbitrary provider messages, partial fields or caller credentials.
        known={'identity_binding_invalid','identity_binding_changed','identity_target_or_fields',
               'identity_component','identity_text_unconfirmed','identity_version_code',
               'identity_deadline','identity_handoff_mismatch','attended_not_authorized',
               'attended_console_unavailable','attended_console_changed','attended_policy_unavailable',
               'attended_already_consumed','attended_native_reader_unavailable','identity_fixed_reader_unavailable'}
        reason=str(exc)
        if reason=='identity_atomic_dispatch_unavailable' and channel is None:
            return {'status':'not_dispatched','reason':reason,'send_phase':'not_sent',
                    'confirmation_requests':0,'guest_sends':0}
        if isinstance(exc,TimeoutError) or reason in ('identity_deadline','guest_read_deadline'):
            phase='not_sent' if channel is None else getattr(channel,'send_phase',None)
            if type(phase) is not str or phase not in ('not_sent','possibly_sent','frame_sent'):
                phase='possibly_sent'
            return {'status':'unconfirmed','reason':'identity_deadline','send_phase':phase}
        return {'status':'unconfirmed','reason':reason if reason in known else 'identity_reader_unconfirmed'}
