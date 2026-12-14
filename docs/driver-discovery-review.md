# Offline discovery candidate (not enrollment or deployment)

Build with JDK 17, the pinned server 10.7.6 reference and a private cache.
Use an isolated SDK with platform 34, Build Tools 34.0.0 and the AGP-required
35.0.0, **no platform-tools**. Do not modify the runtime SDK. Supply the
official Gradle 8.13 binary zip (services.gradle.org), AGP 8.13.1 (Google
Maven), Google Maven/Maven Central/plugin portal module cache, and fresh
private output paths outside the repository. The build checks the Gradle
distribution, AGP jar and project configuration pins, not a transitive
dependency attestation. The detached overlay disables upstream installation,
demo download and debug signing. Both review BuildConfig classes use
BUILD_TIME="0" instead of the upstream build clock. No device tasks.

    python3.12 -B -m scripts.build_unsigned_pair --sdk "$BUILD_SDK" --jdk "$JAVA_HOME" --distribution "$ZIP" --modules "$MODULES" "$PAIR"
    python3.12 -B -m scripts.build_observer_apk --sdk "$REVIEW_SDK" "$OBSERVER"
    PYTHONPATH=tests python3.12 -B -m unittest test_discovery test_unsigned_pair test_deployment_inputs test_guest_platform_payload

After authorization and two original sample objects, the admitted observer
worker can call ObserverDiscovery.handoff with the current launch correlation
and a readiness notification. The notification must return without waiting for
Runner. The owner retains the original local Bundle for receipt correlation.
The server test entry calls RunnerEntry with instrumentation strings
workbench.runner.once.v1.launch (64 lowercase hex) and
workbench.runner.once.v1.deadline (Android elapsedRealtimeNanos upper bound;
not a lease). The latter must cover the Observer deadline and be at most
60 seconds ahead. No Binder is accepted via instrumentation arguments.
No activation or approval is obtained from these strings. The dynamic
receiver is sender-permission guarded; the service remains non-exported.

CHALLENGE, RESPONSE and DELIVER use synchronous Binder identity snapshots.
The callbacks perform no outbound IPC or waits. Workers verify the captured
identity, signing relationship, nonces and Binder references. HELLO carries
the original discovery object. One-way HELLO does not rely on PID; the
Observer checks PID on subsequent synchronous events. A living Binder alone
is not authority: existing inbox admission and lease revocation still govern
use. Worker-side synchronous IPC cannot guarantee a responsive remote;
late results are discarded. The bootstrap launcher, approved transport and
actual platform round trip are not supplied by the JVM model.

## Final identity worksheet — deliberately invalid until independently approved

Use the following **android** rows in order for the existing
workbench.deployment-inputs/2 comparison. Nulls are unavailable, not wildcards.
Populate only from the final signed files and independently approved certificate
digests. Never use the unsigned review APK hashes or the stock runtime pair
in place of these final measurements. The Observer requires the enrolled
issuer asset before final signing. Keep the host runtime pins independent.

```json
[
  ["io.appium.uiautomator2.server", null, null],
  ["io.appium.uiautomator2.server.test", null, null],
  ["io.appium.settings", "0f8de773243d45d2ecd05613e4fcce526d674738b1979212cd2cf5e5fe83f871", "6d1150ac03787964b71ff149f36ba730b578d90909dd26629d21f3d9a3772edb"],
  ["workbench.diagnostics.observer", null, null]
]
```

Observer declares workbench.diagnostics.observer.permission.DISCOVER at
signature protection, server requests it, test instruments that server.
These three use the same approved current signer and separate exclusive UIDs.
Settings remains independently pinned. The offline verifier also requires
the original signed envelope, macOS identities and registered policy;
this worksheet is neither a policy nor a signed message.
