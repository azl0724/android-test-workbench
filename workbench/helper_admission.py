"""Host-only identity contract. No online verifier is admitted yet."""
import re
import math
import copy
import threading
import hashlib
import json

# R2 lifecycle scope. Package names define coverage, never installation proof.
PACKAGES = ('io.appium.uiautomator2.server','io.appium.uiautomator2.server.test',
            'io.appium.settings')

# Installed versionCode 0 is meaningful only for this exact, monolithic
# androidTest build. A debug certificate alone does not identify its bytes.
_TEST_BASE = 'f18ce4e6fc9ca7606875bca4f9739b2e1d3f0bf3544c432e071ff2d24f43ed31'
_TEST_SIGNER = 'a40da80a59d170caa950cf15c18c454d47a39b26989d8b640ecd745ba71bf5dc'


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
        for package, identity in values.items():
            if not isinstance(identity,dict) or type(identity.get('version_code')) is not int:
                raise ValueError('helper_identity_or_ownership_unknown')
            fields={'version_code','signer_sha256','authorization_ref'}
            if identity['version_code']==0:
                fields.add('installed_apk_sha256s')  # complete installed set, base first
                if (package!=PACKAGES[1] or identity.get('installed_apk_sha256s')!=[_TEST_BASE]
                        or identity.get('signer_sha256')!=_TEST_SIGNER):
                    raise ValueError('helper_unrecognized_zero_version_build')
            if (set(identity)!=fields or identity['version_code']<0 or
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


class HelperVerificationAttempt:
    """Single-use interface for a future admitted read-only provider.

    Injection is for host contract testing only. No production provider registry
    exists, and verify_preinstalled_helpers never instantiates this class.
    """
    def __init__(self, expected, *, device_key, lease_key, attempt_key, authorization_ref,
                 provider, active_context, clock):
        if not all(callable(f) for f in (provider,active_context,clock)):
            raise ValueError('helper_trusted_provider_required')
        self._expected=copy.deepcopy(expected)
        self._context=dict(device_key=device_key,lease_key=lease_key,attempt_key=attempt_key)
        if any(not isinstance(v,str) or not v for v in self._context.values()):
            raise ValueError('helper_observation_binding')
        validate_helper_identities(self._expected,self._expected,authorization_ref)
        self._authorization=authorization_ref
        self._provider,self._active,self._clock=provider,active_context,clock
        self._lock=threading.Lock();self._used=False

    def consume(self):
        with self._lock:
            if self._used:raise ValueError('helper_attempt_consumed')
            self._used=True
        if self._active()!=self._context:raise ValueError('helper_lease_not_active')
        observed=self._provider(dict(self._context))
        if self._active()!=self._context:raise ValueError('helper_lease_changed')
        return self._validate_observation(observed)

    def _validate_observation(self, observed):
        return validate_bound_observation(self._expected,observed,**self._context,
                   authorization_ref=self._authorization,now=self._clock())


class LeaseBoundHelperVerificationAttempt(HelperVerificationAttempt):
    """Coordinator boundary, still not connected to production admission."""
    def __init__(self, expected, *, lease, attempt_key, authorization_ref, provider, clock, deadline, authority):
        if not callable(authority):raise ValueError('helper_authority_required')
        self._authority=authority
        self._lease,self._deadline=lease,deadline
        context=dict(device_key=lease.key,lease_key=lease.verification_key,attempt_key=attempt_key)
        def active():
            if not lease.acquired or lease.finished or lease.verification_key!=context['lease_key']:
                return None
            return dict(context)
        super().__init__(expected,**context,authorization_ref=authorization_ref,
                         provider=provider,active_context=active,clock=clock)
        self._binding=hashlib.sha256(json.dumps(dict(context,expected=self._expected,
            authorization_ref=authorization_ref),sort_keys=True,allow_nan=False).encode()).hexdigest()

    def consume(self):
        with self._lease.verification_claim(self._context['attempt_key'],self._binding,self._deadline,self._clock):
            self._current_authority()
            self._fresh_time()
            return super().consume()

    def _current_authority(self):
        current=self._authority()
        if (not isinstance(current,dict) or set(current)!={'authorization_ref','components'}
                or current['authorization_ref']!=self._authorization):
            raise ValueError('helper_authority_changed')
        try:
            validate_helper_identities(self._expected,current['components'],self._authorization)
        except ValueError as exc:
            raise ValueError('helper_authority_changed') from exc

    def _fresh_time(self):
        now=self._clock()
        if type(now) not in (int,float) or not math.isfinite(now) or now>=self._deadline:
            raise ValueError('verification_deadline')
        return now

    def _validate_observation(self, observed):
        # Authority reads may block. Both time contracts use the same sample
        # taken after the final read, never the pre-read observation check.
        self._current_authority()
        now=self._fresh_time()
        return validate_bound_observation(self._expected,observed,**self._context,
                   authorization_ref=self._authorization,now=now)
