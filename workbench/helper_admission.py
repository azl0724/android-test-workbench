"""Host-only identity contract. No online verifier is admitted yet."""
import re
import math

PACKAGES = ('io.appium.uiautomator2.server','io.appium.uiautomator2.server.test')


def validate_helper_identities(expected, observed, authorization_ref):
    """Compare trusted verifier output, not user-supplied claims of installation.

    Pure contract only: this function never creates a session or touches a device.
    Callers must independently establish provenance of both inputs.
    """
    if not isinstance(authorization_ref,str) or not authorization_ref:
        raise ValueError('helper_ownership_unknown')
    for values in (expected,observed):
        if not isinstance(values,dict) or set(values)!=set(PACKAGES):
            raise ValueError('helper_missing_or_extra')
        for identity in values.values():
            if (not isinstance(identity,dict) or set(identity)!={'version_code','signer_sha256','authorization_ref'} or
                type(identity['version_code']) is not int or identity['version_code']<=0 or
                not isinstance(identity['signer_sha256'],str) or
                not re.fullmatch('[0-9a-f]{64}',identity['signer_sha256']) or
                identity['authorization_ref']!=authorization_ref):
                raise ValueError('helper_identity_or_ownership_unknown')
    if observed!=expected:raise ValueError('helper_identity_mismatch')
    return True


def verify_preinstalled_helpers(profile):
    # No static profile flag, package-name list, old receipt, or successful command
    # is evidence of current installed version/signature/ownership. Until a trusted
    # read-only verifier is integrated, all production sessions stop here.
    raise ValueError('helper_live_verifier_unavailable: no session created')


def validate_bound_observation(expected, observation, *, device_key, lease_key,
                               attempt_key, authorization_ref, now):
    """Pure trusted-provider boundary; not an authenticator for profile JSON.

    Caller supplies current live lease/attempt context and a monotonic clock from
    the same process as the provider. Production must never accept this envelope
    from a task file. The production gate remains closed until that provider exists.
    """
    fields={'device_key','lease_key','attempt_key','observed_at','expires_at','components'}
    if not isinstance(observation,dict) or set(observation)!=fields:
        raise ValueError('helper_observation_shape')
    for name,value in (('device_key',device_key),('lease_key',lease_key),('attempt_key',attempt_key)):
        if not isinstance(value,str) or not value or observation[name]!=value:
            raise ValueError('helper_observation_binding')
    start,end=observation['observed_at'],observation['expires_at']
    if (any(type(v) not in (int,float) or not math.isfinite(v) for v in (start,end,now)) or
            not start <= now < end or not 0 < end-start <= 30):
        raise ValueError('helper_observation_expired')
    return validate_helper_identities(expected,observation['components'],authorization_ref)
