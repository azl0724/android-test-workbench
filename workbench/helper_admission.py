"""Independent helper authorization and measurement under the run lease."""
import re
import math
import copy
import threading
import hashlib
import json
import secrets
import time

# R2 lifecycle scope. Package names define coverage, never installation proof.
PACKAGES = ('io.appium.uiautomator2.server','io.appium.uiautomator2.server.test',
            'io.appium.settings')

# Installed versionCode 0 is meaningful only for this exact, monolithic
# androidTest build. A debug certificate alone does not identify its bytes.
_TEST_BASE = 'f18ce4e6fc9ca7606875bca4f9739b2e1d3f0bf3544c432e071ff2d24f43ed31'
_TEST_SIGNER = 'a40da80a59d170caa950cf15c18c454d47a39b26989d8b640ecd745ba71bf5dc'


def validate_helper_identities(expected, observed, authorization_ref, *, final=None):
    """Compare trusted verifier output, not user-supplied claims of installation.

    Pure contract only: this function never creates a session or touches a device.
    Callers must independently establish provenance of both inputs.
    """
    if not isinstance(authorization_ref,str) or not authorization_ref:
        raise ValueError('helper_ownership_unknown')
    base, signer = _TEST_BASE, _TEST_SIGNER
    if final is not None:
        from .deployment_identity import Identity
        if type(final) is not Identity:
            raise ValueError('helper_deployment_identity')
        test=final.builds[1]
        base,signer=test.sha256,test.artifact_signer
    for values in (expected,observed):
        if not isinstance(values,dict) or set(values)!=set(PACKAGES):
            raise ValueError('helper_missing_or_extra')
        for package, identity in values.items():
            if not isinstance(identity,dict) or type(identity.get('version_code')) is not int:
                raise ValueError('helper_identity_or_ownership_unknown')
            fields={'version_code','signer_sha256','authorization_ref'}
            if identity['version_code']==0:
                fields.add('installed_apk_sha256s')  # complete installed set, base first
                if (package!=PACKAGES[1] or identity.get('installed_apk_sha256s')!=[base]
                        or identity.get('signer_sha256')!=signer):
                    raise ValueError('helper_unrecognized_zero_version_build')
            if (set(identity)!=fields or identity['version_code']<0 or
                not isinstance(identity['signer_sha256'],str) or
                not re.fullmatch('[0-9a-f]{64}',identity['signer_sha256']) or
                identity['authorization_ref']!=authorization_ref):
                raise ValueError('helper_identity_or_ownership_unknown')
    if observed!=expected:raise ValueError('helper_identity_mismatch')
    return True


def prepare_run_channel(profile):
    """Prepare a local plan only. Start the private peer under DeviceLease."""
    from .local_run_provider import prepare
    return prepare(profile)


def validate_bound_observation(expected, observation, *, device_key, lease_key,
                               attempt_key, authorization_ref, now, final=None):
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
    return validate_helper_identities(expected,observation['components'],authorization_ref,final=final)


class HelperVerificationAttempt:
    """Single-use comparison of authority and observation under a live binding."""
    def __init__(self, expected, *, device_key, lease_key, attempt_key, authorization_ref,
                 provider, active_context, clock, final=None):
        if not all(callable(f) for f in (provider,active_context,clock)):
            raise ValueError('helper_trusted_provider_required')
        self._expected=copy.deepcopy(expected)
        self._context=dict(device_key=device_key,lease_key=lease_key,attempt_key=attempt_key)
        if any(not isinstance(v,str) or not v for v in self._context.values()):
            raise ValueError('helper_observation_binding')
        self._final=final
        validate_helper_identities(self._expected,self._expected,authorization_ref,final=final)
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
                   authorization_ref=self._authorization,now=self._clock(),final=self._final)


class LeaseBoundHelperVerificationAttempt(HelperVerificationAttempt):
    """Durable claim and two authority reads bracketing a single measurement."""
    def __init__(self, expected, *, lease, attempt_key, authorization_ref, provider, clock, deadline, authority, final=None):
        if not callable(authority):raise ValueError('helper_authority_required')
        self._authority=authority
        self._lease,self._deadline=lease,deadline
        context=dict(device_key=lease.key,lease_key=lease.verification_key,attempt_key=attempt_key)
        def active():
            if not lease.acquired or lease.finished or lease.verification_key!=context['lease_key']:
                return None
            return dict(context)
        super().__init__(expected,**context,authorization_ref=authorization_ref,
                         provider=provider,active_context=active,clock=clock,final=final)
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
            validate_helper_identities(self._expected,current['components'],self._authorization,final=self._final)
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
                   authorization_ref=self._authorization,now=now,final=self._final)


def verify_preinstalled_helpers(channel, *, lease=None, authorization=None, endpoint=None,
                                transport=None, check=None, measure=None, end=None):
    """Verify one selected, locked measurement against an independent channel.

    The channel must already be provisioned by the host, not selected by the
    caller. Its private replies include the live signer and complete APK set.
    The fixed shell read independently verifies versions and installed bytes.
    """
    from .run_provider_channel import RunProviderChannel
    from .run_helper_builds import _BUILDS, Measurement
    if type(channel) is not RunProviderChannel or lease is None or endpoint is None:
        raise ValueError('helper_live_verifier_unavailable: no session created')
    if (not lease.acquired or lease.finished or not lease.verification_key or
            type(transport) is not int or not 0 < transport < 2**64 or
            type(authorization) is not str or not authorization.strip()):
        raise ValueError('helper_observation_binding')
    deadline=min(end,time.monotonic()+15)
    attempt='helper-live:'+lease.verification_key
    scope=dict(resource=lease.key,lease=lease.verification_key,attempt=attempt,
               transport=str(transport),peer=list(endpoint.address),user=0)
    from .deployment_identity import selected_identity
    final=selected_identity(channel,deadline)
    builds=final.builds if final is not None else _BUILDS
    expected={}
    for b in builds:
        entry=dict(version_code=b.version,signer_sha256=b.artifact_signer,
                   authorization_ref=authorization)
        if b.version==0:
            entry['installed_apk_sha256s']=[b.sha256]
        expected[b.package]=entry
    measurement=None
    first_inventory=None

    def authority():
        nonlocal first_inventory
        check(deadline)
        request=dict(scope,phase='before' if measurement is None else 'after',
                     nonce=secrets.token_hex(32))
        reply=channel.exchange('helper_authority',request,deadline)
        check(deadline)
        if (type(reply) is not dict or set(reply)!={'scope','authorization_ref','components'}
                or json.dumps(reply['scope'],sort_keys=True)!=json.dumps(request,sort_keys=True)
                or reply['authorization_ref']!=authorization):
            raise ValueError('helper_authority_binding')
        components=copy.deepcopy(reply['components'])
        if type(components) is not dict or set(components)!=set(PACKAGES):
            raise ValueError('helper_missing_or_extra')
        for build in builds:
            item=components[build.package]
            if type(item) is not dict or item.get('installed_apk_sha256s')!=[build.sha256]:
                raise ValueError('helper_installed_set_mismatch')
            if build.version!=0:
                del item['installed_apk_sha256s']
        if measurement is None:
            first_inventory=copy.deepcopy(components)
        return dict(authorization_ref=authorization,components=components)

    def observe(context):
        nonlocal measurement
        start=time.monotonic()
        measurement=measure(deadline)
        if (type(measurement) is not Measurement or measurement.generation is not endpoint.generation
                or not 0 < measurement.deadline <= deadline):
            raise ValueError('helper_measurement_binding')
        measurement.handoff()
        if measurement.builds!=builds:
            raise ValueError('helper_build_mismatch')
        # The shell independently confirms installed bytes, not signer lineage.
        # Carry the first validated station sample; the attempt checks a fresh
        # second one before returning. Never synthesize observed signers from pins.
        return dict(context,observed_at=start,expires_at=measurement.deadline,components=first_inventory)

    LeaseBoundHelperVerificationAttempt(expected,lease=lease,attempt_key=attempt,
        authorization_ref=authorization,provider=observe,clock=time.monotonic,
        deadline=deadline,authority=authority,final=final).consume()
    if final is not None:
        final.current(deadline)
    check(deadline)
    measurement.handoff()
    return measurement
