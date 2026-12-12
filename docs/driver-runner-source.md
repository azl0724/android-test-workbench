# Detached runner source candidate — not a deployed runner

The [driver 8.7.3](https://github.com/appium/appium-uiautomator2-driver/tree/f48e7591b63ba7ff95b793f54bb8fe4da67c6293)
and [server 10.7.6](https://github.com/appium/appium-android/tree/31de0505539af35602cbe62519d95702702b8195/packages/uiautomator2-server)
snapshots match the tree IDs in [references](../references/README.md).
Both carry Apache-2.0 licenses. The local server npm package gitHead also
matches the upstream commit. The overlay marks changed files and keeps
upstream notices and license. The driver, snapshots and APK pins stay intact.

With JDK 17, Git, Android SDK 34 and build-tools 34.0.0:

```sh
python3 -I -S scripts/build_runner_source.py --sdk "$WB_INVENTORY_SDK" /tmp/new-private-review-dir
PYTHONPATH=tests python3 -m unittest -v test_runner_source
```

Use a fresh private directory outside the checkout. The script verifies
before/after hashes of the three patched files, builds **only** the new
producer DEX and separately compiles the observer veto against the existing
companion. No Gradle wrapper download, APK production, signing or device I/O.
Do not load the DEX into stock APKs. The overlay needs a separate test build
of **both** server and instrumentation, with separate review and new pins.
The original manifest and server have effects outside this review; the
overlay is not a deployment or approval path.

The upstream compile tasks are `:app:compileServerDebugJavaWithJavac` and
`:app:compileServerDebugAndroidTestJavaWithJavac`. The wrapper requests Gradle
8.13. The local offline compile attempt with installed Gradle 9.6.1 stopped
at missing Android application plugin 8.13.1, before handler compilation.
Supply reviewed Gradle 8.13 and offline dependencies from the pinned catalog
before testing integration. No substitutions of other plugin versions.

## Evidence boundary

* The androidTestServer method opens one scope per process using the actual
  AndroidX instrumentation and server singleton. Only this scope creates
  its Binder. Closing the scope disallows later consumption; it is not death.
* NewSession reserves before initializing and records the exact session
  object and matching response ID. DeleteSession checks that object and ID
  before cleanup. It records a queued stop only when postDelayed succeeded.
  Neither event attests that the response bytes reached the client.
* RunnerSource.take is local only. A reviewed sender in the runner process
  must consume ENTERED, CREATED and DELETE_SCHEDULED in order before the
  local deadline. Failure loses the attempt; no retries or late collection.
  No channel, signer, authority or process-wide listener is configured.
* Required next: an independently admitted, revocable, single-use transaction
  bound to this resource, ticket, held lease, selected transport generation
  and launch. Bind the exact remote token to the attempt before accepting
  requests. No caller-supplied Binder, argument, PID or package string
  authenticates it. Keep the two inventory challenges and authorization
  independent. The observer calls ObservationAttempt.arm only in the
  authenticated runner transaction, started and deleted only at independently
  confirmed inner replies. Verify the same remote object at each handoff,
  recheck authority and deadline on every commit and discard late evidence.
* ObserverCorrelation.finish is a **veto**, not a receipt issuer. Call only
  on already authenticated same-boot samples with the confirmed inner ID.
  It consumes terminal once and checks interleaved elapsedRealtimeNanos
  order. Token death alone proves neither instrumentation exit nor either
  helper terminal. Still require independent exit for this launch, matching
  outer DELETE and separate owned terminal observations for both helpers;
  missing evidence retains quarantine. No approved live sender is asserted.

JVM tests cover object/session substitution, replay, ordering, expiry,
failed scheduling and missing death; they do not observe a Binder transaction,
HTTP delivery, device lifecycle or production authority.
