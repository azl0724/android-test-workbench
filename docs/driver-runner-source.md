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
before/after hashes of the seven patched files, builds the new producer
DEX and separately compiles the observer inbox with the existing companion
into observed/classes.dex. No Gradle wrapper download, APK production, signing or device I/O.
Do not load the DEX into stock APKs. The overlay needs a separate test build
of **both** server and instrumentation, with separate review and new pins.
The original manifest and server have effects outside this review; the
overlay is not a deployment or approval path.

The unsigned review build uses Gradle 8.13 and Android application plugin
8.13.1 with an isolated offline cache, disabled signing and no device tasks.
Only the runner end is in the APK pair. To package the independent observer
in a fresh private output directory using SDK 34 and build-tools 34.0.0:

```sh
python3 -m scripts.build_observer_apk --sdk "$WB_INVENTORY_SDK" "$NEW_OUTPUT"
```

The APK adds one non-exported bound ObserverService to the observer DEX.
No launcher, intent filter, permission, shared UID, network bootstrap or
instrumentation is declared. Only the three fixed helper packages are
named for visibility. Visibility does not prove APK access. No signed
artifact or production pin is supplied by this build.

The internal entry is ObserverService.bindInventory(app, end) on a worker
in workbench.diagnostics.observer after independent redemption. It uses
an explicit Context.bindService with BIND_AUTO_CREATE. Only the exact
process-local Binder class can be claimed, once per service instance.
It implements no remote transactions. There is no command to start this
from shell or another APK. Binding is not approval. No external Intent
can supply a ticket, challenge, device, callback or launch parameters.

The reviewed local owner must use try-with-resources, call close on
revocation, and call Binding.read once per installed_on request with its
distinct challenge and bounded budget. The inbox checks two consistent
three-package batches. The owner must verify each result independently;
neither read issues a launch Bundle or grants permission. The local
elapsed-realtime deadline is capped at 30 seconds, also checked at result
delivery. Timeout, disconnect, destruction or a failed read invalidate the
binding and request unbind. OS scheduling, blocked platform calls and
process death are not bounded by this timer; retain the external watchdog.
Each batch pins the earlier of its own deadline and the binding deadline
at read entry. Revocation and that cutoff are checked before platform reads
and at delivery; an already dispatched operation can drain and its descriptor
must still close. A closed binding is not proof of release. The local owner
checks releaseStatus() (unconfirmed, unbound or unbind_failed) and retains
cleanupFailure() locally for asynchronous errors. Synchronous teardown
errors are suppressed on the primary failure, not substituted for it.
Failures before bindService (including expiry while preparing the explicit
Intent) incur no unbind obligation and attach no pending receipt.
If a callback still owns cleanup when binding fails, the primary exception's
getSuppressed() includes a local ObserverService.ReleaseReceipt. Retain this
attempt-specific object and check releaseStatus() and cleanupFailure() on it
without waiting or retrying unbind. Only unbound confirms release; this is
neither a transferable credential nor a durable record across process death.

The repository has no authenticated Android process bootstrap carrying
the redeemed station ticket into this package. The Mac installed_on
interface supplies challenges, not that channel. Neither automatic startup
nor inventory reads happen on APK installation or simple component binding.
Deployment still needs an approved in-process activation owner, scoped
revocation and deadline delivery, exact build pins and reviewed signatures.

## Evidence boundary

* The androidTestServer method opens one scope per process using the actual
  AndroidX instrumentation and server singleton. Only this scope creates
  its Binder. Closing the scope disallows later consumption; it is not death.
* NewSession reserves before initializing and records the exact session
  object and matching response ID. DeleteSession checks that object and ID
  before cleanup. It records a queued stop only when postDelayed succeeded.
  Neither event attests that the response bytes reached the client.
* An assigned session is not live until CREATED publication returns. If
  creation fails, the originating handler alone can retire the same local
  instrumentation, server and session object/ID once. Clear pending actions,
  unwind started listeners in reverse order and queue a guarded stop. Each
  dispatch (including the delayed callback) must precede the observation
  deadline plus one second; this does not bound platform call completion.
  Never extend the evidence deadline, retry a command or emit DELETE for
  compensation. Secondary errors remain suppressed on the creation error.
  Even a queued stop leaves the outcome unconfirmed and isolated.
* The detached settings reset defers notification startup to NewSession.
  Each listener tags the inactive-to-active transition with its scope under
  its own monitor, before registration can fail. Retirement checks that tag
  inside the same monitor; a pre-existing or restarted listener is not ours.
  This is logical deactivation, not proof of OS unregister or process exit.
  The action manager lookup and Handler construction precede the last
  dispatch checks. Delayed shutdown checks again inside the server lock.
* RunnerLink consumes ENTERED, CREATED and DELETE_SCHEDULED in order before
  the local deadline. Failure loses the attempt; no retries or late collection.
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

## Private Android handoff (not activated)

Only the independently approved deployment owner may redeem a signed launch
under the station's resource, held lease, selected generation and attempt.
No station activation or transport is implied by this code. A reviewed local
owner in the observing process must hold that redemption for the entire
operation, construct exactly one ObserverInbox per redemption, supply the
two distinct inventory challenges, compare both results independently and
close the inbox on revocation, timeout or any uncertain operation.

The local Binding.takeRunnerArguments(first, second) consumes the two exact,
ordered, immutable results from that Binding, under its retirement lock.
Before issuing the Bundle, the observer checks the installed test package's
AndroidJUnitRunner registration targeting the server. The observer, server
and test must have exclusive current-user UIDs and the same single signer;
the server and test versions and signer digests must still match inventory.
PackageManager calls run outside the retirement lock under the original
deadline. Revocation or lookup failure consumes the reservation without
issuing. These checks neither pin new APKs nor guarantee that installations
remain unchanged after lookup. The launcher must independently verify
approved artifacts and authorize the actual dispatch.
It gives the in-process owner the original inbox Bundle once, not a copy
from another binding. The maps correlate reads only; neither they nor this
Bundle authorize dispatch. A repeat or mismatch retires the inbox. The JVM
test passes this Bundle to RunnerSource.enter using synthetic Android APIs;
that is not an OS launch, a trusted bootstrap or a physical observation.

The owner retains the original in-memory Bundle, never the runner's parcel
copy. Only after authenticating the corresponding inner HTTP replies may
it call Binding.createdReply and Binding.deletedReply on that handle.
Binding.finishCorrelation consumes the same inbox's terminal observation
and closes the binding. A match is a correlation only, not a release or
proof of either helper's exit. Revocation or a missing, late or mismatched
event invalidates this path. There is still no external Android activation
entry and no approved issuer delivering these replies on this device.

The inbox produces one in-memory Bundle for that launch only. It contains
a Binder and a local elapsed-realtime deadline, not a grant. Never serialize
it or substitute shell arguments. No exported component, lookup service,
permission or signing change is added. Context.startInstrumentation is not
called: it may kill an existing target. No authorized Android issuer/launcher
or verified live delivery of the Bundle has been established.

The test design requires API 29+, user 0, two distinct exclusive UIDs for
io.appium.uiautomator2.server and workbench.diagnostics.observer, visibility
of both packages, and the same current single signer without rotation. These
are extra vetoes, not proof of approval, signing provenance or APK identity.
The observer name is a build constraint, not an assertion of installation.
The station must independently pin the exact reviewed builds.

An untrusted launch endpoint sees only HELLO with a fresh proof callback
and its own deadline. Both directions check the kernel calling UID and
PackageManager. PROVE must return the same inbox and a fresh per-attempt
Binder, echoed by all synchronous events. Each event must also carry the
same runner lifetime object. No producer fact is sent before the reverse
call succeeds. The local owner alone supplies independent inner replies;
there is no Binder opcode for these, finishing, issuing or approving.
State commits recheck the local deadline and revocation after external work.
Synchronous Binder calls have no guaranteed return time. The owner must
enforce an independent watchdog; an incomplete call never proves cleanup.

HELLO and PROVE are one-way; EVENT and ADMIT_CREATE require a reply. Only
the additional libbinder TF_ACCEPT_FDS bit is tolerated. Actual file
descriptors in either direction are forbidden.

Between ENTERED and the first NewSession reset, the runner spends its local
reservation and synchronously requests ADMIT_CREATE. The observer commits
one admission under the revocation monitor for the same invitation, runner
object and deadline. This commit orders admission against revocation; it
is not proof of creation. The runner requires the matching reply and a
still-active, unexpired scope before returning to the handler. Lost or late
replies never permit reset or retry. Revocation after grant commit cannot
atomically undo an in-flight operation across processes. Keep incomplete
outcomes isolated; CREATED, inner replies, scheduled deletion and independent
exit observations remain separate requirements.

JVM tests exercise the actual Java handlers with synthetic Parcel, UID,
PackageManager, clock and inventory boundaries. They do not establish kernel
Binder behavior, package visibility, launch compatibility or device results.
