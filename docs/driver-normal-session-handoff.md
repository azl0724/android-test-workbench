# Normal run/retest: protected session handoff

The Mac host now links the read-only release-material reader
`_workbench_release_v1.approval()` into the executable. Build with
`python3.12 -I -S scripts/build_station_host.py DEST` (fresh local directory).
`DEST/workbench-host --check-deployment` checks the installation without
reserving a lease, requesting presence, selecting a transport or starting Appium.
Exit 0 means release and enrollment verified, **not** a live session grant.
The public build has both built-ins, an empty release policy and no linked
resource custodian. A built-in symbol is not a deployment authorization.

For an offline handoff only, use a fresh private output outside the checkout:

```sh
python3.12 -m scripts.release_inputs prepare --sdk "$WB_INVENTORY_SDK" "$NEW_OUTPUT"
python3.12 -m scripts.release_inputs verify "$NEW_OUTPUT/review-inputs.zip" --sha256 "$SEPARATE_DIGEST"
```

Retire v1 archives: the launcher embeds build-local interpreter paths.
Keep the host binary local. Privately transfer only the v2 archive (unsigned
Observer APK and measurements.json), with the archive digest sent separately.
The builder compares local file generations and hashes across the build check,
deployment preflight and packaging, including the full sealed payload. The
payload index hashes compact sorted ASCII JSON mapping each relative payload
name to its SHA-256. Only the checked Android bytes enter the archive.
Verification checks transfer integrity and recomputes APK and DEX hashes
without extracting or executing received files. Host, interpreter, payload
and preflight measurements are local observations, not independently verified
by the recipient or proof of provenance. No host, payload, enrollment, keys
or signing envelope are included. It is not a runnable install.
It contains neither server nor instrumentation APKs. Review those separately
and remeasure all final signed packages and current signer identities. Never
use a review digest in place of the final mapped image, policy, scope or pin.

The release custodian supplies detached *public* material beside the final
executable, in the fixed regular file `station-release.v1`. Binary layout:
ASCII `WBREL001`, two unsigned big-endian 16-bit lengths (PEM and signature),
64 lowercase ASCII hex bytes each for scope and pin, exact verifier PEM bytes,
then the detached signature bytes. No trailing bytes or indirect links.
The reader has no caller-selected path, signing API or private key. Presence
alone never changes policy. The existing independent release signature,
compiled policy, mapped executable and separate resource verifier still have
to match. The product builds and strongly links `WBOpenManagedStation(void)`
in every distribution. In the separate --check-build process it constructs
the product runtime without invoking custody. This is not enrollment.
The public builder exposes no plugin, FD, URL or runtime provider switch.
The public executable now defines WBCustodyEnrollment, WBCustodyAuthorize,
WBCustodyRedeem and WBCustodyRevoke. These functions own one private native
reservation slot for the original process and interpreter. Symbol presence
does **not** set custodian_linked. The builder now links station_provider.c
with WB_MANAGED_CUSTODIAN. Its public record has null enrollment fields
and no exchange; WBHasCustody remains false. No CLI, environment variable,
file in the installation or Python setter can enroll it.

**Candidate private build contract (requires independent review).** The
product defines WBEnrolledAuthority and the strong symbol
`WBConfirmRedemption(intent, signature, ticket, end)`. A reserve/cancel-only
object is insufficient. The native slot calls this once, after the host's
two signature checks, using only the exact objects it retained. The issuer
must atomically match and consume its still-live reservation, using the
same cancellation fence as reserve and cancel, within the original deadline.
This is a local bounded operation under the lease, never a device invocation.
In the sealed host return a pair of the exact ticket and the original
verified acknowledgement bytes, not a flag or replacement ticket.
A lost, late, cancelled or mismatched reply spends the attempt without
publishing the ticket. Cancellation remains by original intent, even if
the issuer already consumed it. Object identity is not a signature.

Compile the local custody client with
`python3.12 -I -S scripts/build_exchange_object.py DEST`. Its arm64
`exchange.o` implements the static exchange symbol; it is not a signer.
The sealed `workbench/station_exchange.py` requires the independently
reviewed station scope's local Unix socket path, effective uid and Apple
anchored peer CDHash in its build-only `_PEERS` table (empty publicly).
The client checks LOCAL_PEERTOKEN against that exact code requirement
before sending any claim. A path alone grants nothing. No listener is
created. The separate owner must authenticate the client and independently
authorize the intent, serialize cancellation against reserve/redeem and
honor the original deadline even after the connection is lost.

One AF_UNIX stream per operation. The client half-closes its write side
after the entire request. Big endian request: WBC1, operation u8
(reserve 0, redeem 1, cancel 2), Mac monotonic deadline ns u64, intent and
proof lengths u16 each, exact intent then original proof (redeem only).
The only accepted reply is WBA1, matching operation u8, signature length
u16 (1..1024), exact detached signature and EOF. No object or FD transfer.
The native slot and decision server still verify issuer bytes and control
publication. The local dormant identity supports cancellation; it does
not implement device custody. Without an independent transport/Observer
owner the existing readiness check fails before any device work.

Issuer-side integration (not part of the client): build the arm64 CPython
3.12 builtin with `python3.12 -I -S scripts/build_custody_receiver.py DEST`.
The independently approved resource owner must statically link
`custody_receiver.o` with Security/CoreFoundation, register
`PyInit__workbench_custody_peer_v1` as `_workbench_custody_peer_v1`
before isolated initialization and include the reviewed workbench modules
in its sealed payload. The owner pins the exact approved client tuple
in `workbench.custody_receiver._CLIENTS` under its release policy.
No default tuple, credential, listener, activation or service installation.

The trusted owner retains one `Receiver(policy, issuer)` per attempt and
passes one accepted local stream and its own absolute deadline to
`serve(peer, end)` for each operation. Allow concurrent cancel. The peer's
audit token, process, intent and lease generation must stay identical.
The server checks the original station marker and active exclusion without
adopting the lock. Exclusion alone identifies no process. The signed client
continues to hold and revalidate its own descriptors. Independent issuance
must enforce durable uniqueness by lease and fence by exact intent even
across process loss; the in-memory decision is not that durable store.
The owner supplies its existing reserve, redeem and cancel operations,
returning only the signed bytes specified below. No PyObject goes over
the wire. Loss of evidence returns no success; cancel remains possible
after loss of the original lease. Do not infer a service deployment from
the builtin or from a successful framing test.

For the bounded service use
`python3.12 -I -S scripts/build_custody_service.py DEST`. The resulting
arm64 archive includes the peer builtin and the frozen CPython 3.12
receiver modules. Link the archive **instead of** the standalone builtin
into a dedicated, independently approved owner process with Security,
CoreFoundation and the matching CPython. Call `WBRegisterCustodyService`
before isolated no-site initialization with frozen imports enabled.
From the main interpreter holding the GIL call
`WBRunCustodyService(issuer, listener, end)` once. The owner retains the
issuer and an exclusive, nonblocking AF_UNIX listener in a private directory
at the path sealed in `_LISTENERS` for the single approved policy. There
is no FD number, path, Python source or issuer option on the command line.
Use a deadline covering cancellation, not just reservation. Authentication
waits are capped locally at 30 seconds, not the entire service or request.
Three separate streams allow cancellation during an outstanding operation.
The service never creates/unlinks the listener or resets an attempt. On
uncertain drain the owner retains fencing and cleanup responsibility;
no second call or shutdown of an interpreter with pending work. A completed
drain is not a device receipt. The linked `check-custody-service --check-service`
has no issuer or socket and checks only the public unenrolled path.

**Dedicated executable.** The service build now links a no-argument
`workbench-custody-owner` alongside the embedding archive. Its isolated
main imports only the frozen product and interpreter libraries. No issuer
or listener argument is accepted. The public build stops with
`custody_service_not_enrolled` before any hardware or listener lookup.

The private executable additionally requires a sealed, independently
approved custody_issuer._OWNER entry for the exact release policy:
release public PEM and detached release signature, existing hardware
application tag, exact command and normalized intent digest, and a positive
maximum run duration in ns. Review those inputs and the final owner image
independently; the launcher release signature does not approve the owner.
The hardware path is limited to an already authorized noninteractive
P-256 Secure Enclave reference matching the exact enrolled public point.
No key creation, import, export of private bytes, prompt or fallback.
RSA-only enrollment needs a separately approved implementation.

Receiver authenticates the client and checks the actual lease; the journal
commits the operation before OwnerIssuer consumes the approved signing
capability. It signs only the exact reserve intent or canonical redeem/cancel
acknowledgement. Local cancellation fences publication, not device shutdown.
The process has a 90-second outer bound; keep the entire attempt and drain
within it. An unconfirmed drain or timeout retains external cleanup duty.

For the enrolled station, both `run` and `retest` require an explicitly
approved short task, e.g. `"limits":{"max_seconds":60}`. This is the **total**
from reservation setup through cleanup. The unchanged 900s default, totals
at or above 90s and totals at or below 5s fail before acquiring a new lease
(`driver_owner_budget_incompatible`); no task or intent is rewritten.
Passing this check grants nothing. The owner must still have strictly more
time left than the remaining attempt, and its independently enrolled limit
must cover that attempt. Setup spends the same budget. Business HTTP stops
5s before the original attempt end; DELETE and terminal checks have at most
5s and never extend the attempt. Missing enrollment and earlier admission
failures take precedence over the budget hint.

**Private offline job review, not registration.** From a canonical short
private project directory, use a fresh child (Darwin arm64 Python 3.12):

    python3.12 -I -S scripts/stage_custody_owner.py build "$(pwd -P)/s"
    python3.12 -I -S scripts/stage_custody_owner.py verify "$(pwd -P)/s" REVIEW_SHA256

Keep the printed review digest independently of the three local files.
Build exit 0 means the unsigned, non-executable owner, disabled plist and
review.json agree. Verification prints integrity=ok but exits 2 because
deployment remains withheld; inconsistent inputs exit 1. Neither exit
authorizes installation. Keep paths, files and private measurements local.
The digest is an integrity comparison, not an identity or approval.
Version 2 binds the staging and host build helpers as well as the native
inputs and frozen modules. The offline compiler reads a checked private
copy of project sources, not the checkout's native include directory.
Verification rechecks the original private directory and exactly three
private files after tool completion. Version 1 digests are not accepted.

With all six tables empty, the plist points only at this exact staged image
and a non-created staging-local review.sock. This is **not** a registered
address. Partial enrollment fails staging. Nonempty tables require the full
client, peer and issuer records, recomputed scope and image pin, independent
public keys and a verified existing release signature. No hardware handle
is requested. The listener comes only
from the sealed policy, cross-checked against the client scope in _PEERS;
the journal path digest and required schema are bound without opening a DB.
Neither presence nor a matching path verifies an enrollment or signature.
The independent release and resource owners must review final image identities,
client and issuer records, approved job location and the durable journal below.
The review plist is not relocatable; Disabled is not an access control.
SockPathName selects Unix, not TCP. A plist lint cannot attest O_NONBLOCK;
the native consumer still checks the single inherited FD at runtime.

**Durable owner entry.** The same archive also exports
`WBRunCustodyOwner(issuer, end)` for a dedicated isolated main interpreter
registered as above. It consumes one already provisioned nonblocking
launchd socket named WorkbenchCustody. The same sealed AF_UNIX path,
directory and peer checks apply. No job creation or activation from CLI
arguments. Both entry points require the same independently approved
reserve/redeem/cancel capability. A pre-existing signed owner must supply
it; this library has no signing key or key lookup.

Seal `custody_receiver._JOURNALS[policy]` to a durable owner-private
absolute canonical file (0600 in a 0700 directory, local filesystem).
Provision once using custody_journal.initialize on a fresh path; never
replace or reinitialize on restart. The service opens only an existing
database. Keep it protected against deletion, rollback and other writers
across upgrades. No ledger entry is permission. The owner commits intent
and lease digests before issuer dispatch, consumes redemption once and
persists a stop before external cancellation. Ambiguous dispatch is spent,
not confirmation. On loss or restart, never resume a previous grant;
the independently authenticated owner remains responsible for fencing
outstanding work. A pending external operation must honor cancellation
even if its callback starts after the fence. Private preconditions absent:
`check-custody-service --check-owner` exits 2 before listener acquisition.

The private build target is
`python3.12 -I -S scripts/build_station_host.py --link-exchange INPUTS DEST`.
It links, but does not run, install or approve, an unsigned non-executable
host. In an independently reviewed private checkout the existing
`_RELEASE_POLICY` pair must also have a build pin in
`scripts/station_exchange.py:_OBJECTS` (same pair plus SHA-256 of the
reviewed endpoint object). Neither set is populated by this command.
INPUTS is a private directory of exact `release.pem` and `issuer.pem`
public verifiers, `resource.sha256` and `grant` as below, and
`exchange.o`, a thin arm64 Mach-O object compiled against
`adapters/macos/station_exchange.h`. Its sole public definition must be
`WB_AUTHENTICATED_EXCHANGE`. No credentials, header, code search path or
runtime endpoint selector is accepted as input. The separately supplied
object must implement the actual authenticated in-process handoff; a
remote byte reply alone cannot supply a dormant PyObject. Private link
success is not enrollment. The final signed image and independent envelope
still require the original approval and runtime preflight.

The older separately controlled build with WB_PRIVATE_ENROLLMENT requires a private
station_enrollment_private.h defining WB_RESOURCE_DIGEST, WB_GRANT,
WB_ISSUER_PEM and WB_AUTHENTICATED_EXCHANGE (a fixed function name). The
public builder does not set this flag. Neither build route supplies the
independent issuer's service or any deployed endpoint identity.
Static values alone are insufficient. The exchange receives
(operation, exact intent, reservation signature or NULL, dormant ticket or
NULL, absolute host deadline). Reserve returns the existing pair, redeem
receives both objects, and cancel needs neither. Redeem and cancel return
detached issuer acknowledgements only after independent consumption or
fencing, never a boolean. Verify with the enrolled resource public PEM on
compact ASCII JSON `["workbench.custody-ack/1",operation,H(intent),proof]`,
where operation is "redeem" or "cancel", proof is H(reservation signature)
or null respectively. H is raw-byte SHA-256 lowercase hex. The independent
implementation must enforce its deadline, release the GIL for any waiting
and make cancellation effective even across lost replies.

The product host additionally builds the local custody decision server
(`WB_SERVER_DECISIONS`). One private native slot owns one transaction. It
durably claims the lease after the external reserve reply, checks the
reservation signature and the live deployment at reservation, consumption
and delivery, and fences the retained generation before external cancel.
The consumption transition precedes the independent redeem call; missing
acknowledgement never reopens that transition. Only the native slot can
advance to delivery after the verified same-object reply. The decision
server is not a signer or a replacement for the external exchange. The
private port appends the original local ServiceGeneration to the verified
pair at delivery. It stays in-process; a replacement object, including
one first seen during wrapping, cannot become the new baseline.

The exchange is not a device-side channel. Its return type includes a local
Python object; neither that object nor the lease tuple belongs in a Bundle.
The detached observer builds a package-private verifier (`RedemptionProof`)
for the existing redeem acknowledgement bytes (RSA or EC). The authenticated
owner must independently know the enrolled public key and expected pair of
digests. Neither a key from the message nor a valid historical signature
establishes a live lease. In the sealed build the private slot returns the
same ticket and verified acknowledgement together. The first selected
read is `installed_on(endpoint, socket, tid, lease, take, challenge, end)`;
the second has no activation argument. The enrolled receiver calls
`take()` synchronously exactly once when ready to accept the frame, on
the invoking thread. No activation bytes precede this commit. Withdrawal
and acceptance share both generation barriers, but waiting for a receiver
or its reply holds neither. A missing take, late reply or legacy argument
error never causes retry. The callback itself must not leave the host.
For authenticated record transport the receiver instead invokes
`take(inventory_record=True)` at that same one-time commit. The result is
ASCII WBI1, the original 32 raw challenge bytes, a big-endian uint16 WBR1
length, and the exact WBR1 frame. Never retry in raw mode. The entire
record, including the outer challenge, requires authenticated transport;
the issuer acknowledgement covers the inner commitments, not the challenge.
The raw frame is ASCII WBR1, SHA-256(intent), SHA-256(reservation signature)
(both raw 32 bytes), a two-byte big-endian length and exactly that many
redeem signature bytes (1..1024). It is private, never logged or stored.

The authenticated in-process Android owner must already have reserved
the same 64 commitment bytes independently, exactly once, with a local
elapsed-realtime deadline. Never initialize it from the frame. The manifest
creates ObserverApplication; startup alone performs no enrollment or I/O.
Before requesting WBI1 the authenticated local owner creates one
`ActivationDelivery(reserved, challenge, localCutoff, leaseWithdrawal)`
with its independently reserved Attempt, original challenge and the earlier
Android batch/lease cutoff. Use a dedicated CancellationSignal, never
replace its listener, cancel on loss or revocation, and close the delivery
at teardown. Call deliver on the worker only for a complete authenticated
message. Use the same delivery's second(challenge, localCutoff) for the
next read and original Attempt for observed(). Keep both Observation.batch
references local, never rebuild them from the wire.

For WBI1 both installed_on replies are (bytes, independent grants), not
(mapping, grants). Send Observation.record() over the same authenticated
lease channel only. WBO1 is 285 bytes: ASCII magic, one byte ordinal (1/2),
32 bytes SHA-256 of the exact WBI1 or preceding WBO1 respectively, 32 raw
challenge bytes, then server, server.test, settings in that order. Each
row is an unsigned big-endian 8-byte version below 2^63, 32 raw signer
digest bytes and 32 raw base APK digest bytes. No paths or grant strings.
The chain correlates replies, not identities. The transport must independently
authenticate the enrolled instance, bind it to the actual selected endpoint,
lease and generation, fence sends on cancellation and report channel loss.
An Android record alone never establishes a grant, a terminal or a live peer.
WBC1 supports only local custody operations; _Dormant has no installed_on.
This changes the application record contract, not the set of enrolled
transports. No public build opens a connection or receives external messages.

For the underlying WBR1 stream the local owner reserves once before ingress, closes the
returned Attempt on loss or revoke and opens its single receive(challenge,
remainingNanos) channel before pulling the host frame. Only the authenticated
in-process transport writes WBR1 fragments to that channel. On authenticated
end of message call finish() on a worker for the first inventory; close
without finish aborts, even for a complete prefix. The receive budget includes
transfer, verification, binding and sampling. The second worker request calls
secondInventory with its own challenge and remaining budget, never a frame.
The channel is not an authenticator, a network listener or a source of grants.
This consumes the attempt
before verification, checks the signature against the enrolled public
SPKI in the approved observer APK (assets/workbench/issuer.spki) and
registers the binding for cancellation before the first bind. Use the
same Binding via observed() after both reads for the checked runner handoff.
The public APK contains no enrolled key. The independent authenticated
owner, exactly-once provisioning, transport and original deployment
approval remain required. Neither the parser nor its verifier supplies
those facilities. No host clock conversion or exported component.

Private offline packaging can use `python -m scripts.build_observer_apk
--sdk "$sdk" --approved-station "$private" "$out"` only from a trusted
checkout containing the independently approved release policy. This is
not a runtime enrollment option. The private input directory contains
the final workbench-host, station-release.v1, issuer.pem (exact public
PEM bytes), resource.sha256 (64 lowercase hex bytes) and grant (exact
UTF-8 reference, not a credential). No line trimming. The latter three
are the existing enrollment preimage, not a second source of approval.
Verify the detached signature, approved scope, exact image pin and key
separation before building and again before packaging. Only the DER
public SPKI goes into the observer. Keep this private APK out of the
unenrolled archive. This offline check neither executes the image nor
establishes a live station. Public builds have no approved policy.

The returned ticket must still bind the selected socket and generation.
Only a separately authenticated owner in the Observer process can consume
the two installed_on challenges, verify their grants, and deliver the
single Bundle to the fixed runner while propagating expiry and revocation.
The Mac deadline is not an Android elapsed-realtime timestamp. Neither
the ticket nor a caller-supplied deadline is an Android launch credential.

The resource owner must supply the pre-approved resource digest, exact grant
and public verifier, plus the independent issuer's reserve/cancel operations.
Reserve must check the precise scope, original launcher and lease, retain
the reservation by exact intent and return a signature and dormant resource
ticket. No phone, transport, listener or launch at reservation time. The
ticket stays private until the two signature checks and live lease recheck.
Redeem transfers that exact object once. Cancel fences a pending or returned
reservation by the same bytes, even if reserve lost its reply. No retry
or release inferred from a timeout, slot destruction or local cancellation.
Active tickets still require independent live ownership and exit evidence.
The public builder has no runtime authority switch or signing credentials.

The embedded launcher confines issue and redemption to the synchronous
reserve call on the thread holding the original DeviceLease. The dispatch
frame is process-local, is removed on unwind and is not a credential.
Before asking for a signature ManagedStation rechecks the mapped release,
resource enrollment, exact intent bytes and live lease descriptors. It
verifies the issuer signature before admitting a single exchange; reserve
still verifies the signature independently. A reservation revocation
invalidates the returned ticket generation locally even if the issuer's
reply is lost. A racing, late redemption cannot publish a usable ticket.
The host never signs an intent, imports a key or infers Android authority
from a local reservation.

After redemption, IssuedTicket carries the signed resource digest, lease
generation and run deadline. Its one selection attempt must go through
the sealed owner's wire guard (lease, service, then ticket generation).
The returned socket must be the very socket on which the guard ran.
No retry after uncertain delivery. The inventory is read from the redeemed
ticket, not inferred from the separately pinned helper artifacts. A peer
exit and terminal must match the observed start handle, generation and
inner session; the router still checks the independent event stream.

This first **selection** is not a wireless transport import.
`host:tport:serial` requires an existing transport in that exact server.
The inherited listening socket only accepts host clients. This build has
no Android transport ingress, live PackageManager signer observer or
independent device-side exit feed. No shared daemon, discovery or outbound
connection may be substituted. These remain product integration gaps.

The runtime binds one challenge, signature, process and activation. Under
the existing coordinator/lease, its ticket accepts only a sealed endpoint,
the selected Unix socket and positive transport ID. Authority inventory
calls use `installed_on(endpoint, selection, transport_id, lease_key, [first take,] challenge, deadline)`
on the genuine ticket, rechecking before and after; there is no ambient
inventory fallback. The separate pinned byte measurement remains mandatory.
Peer startup is single use even on lost reply. Instance/exit observations
must name that returned object; cleanup is addressed to this ticket only.
No stop-by-PID, discovery, transport opener or Android permission is added.

Route A is the stock driver and remains blocked on its global policy conflict.
Route B with both scope files uses `ScopedLegacyDevice` and `owned_session`; a bare
serial or an ambient Appium URL is not a fallback.

Both normal commands first consult the product's existing local lease directory
for the scoped selector. An active/abandoned record or a competing lock is a veto.
A positive host observation (`prior_clean_record`) or a first-use directory does
not authorize the selector or activate a lease. The exclusive lifecycle must
recheck the state before any session. No guest reads or reconciliation occur here.

**Remaining production boundaries**, independent of the local veto:

- Resource coordinator: independently bind this task, operation and selected
  transport to the live exclusive lease. Profile equality is not an issuer.
- Helper verifier: the installed build comparison now runs under the lease,
  bracketed by two independent coordinator reads. Their production source,
  including authorization and live package signer information, is not deployed.
  Process-name signals, past component receipts and host pins cannot supply it.
- Lifecycle observer: bind the created session, DELETE acknowledgement and actual
  helper terminal events to the same attempt. `trusted_receipt` has no production
  source. Do not start first to discover whether cleanup is possible.

No provider is selected from task JSON, environment or an import path. The
read-only veto is not evidence that these three boundaries have been satisfied.

### Original Mac: separate local nomination candidate (not session admission)

`inspect-quarantine --guest-read-config PRIVATE --attended-resource-nomination`
uses the existing private #7/rev1 selector solely as a proposal. Before any
selection the in-process macOS prompt asks the console operator to compare the
displayed target with their independently held private registration. An unlocked
console, the file alone, historical approval and a successful transport lookup
are not a nomination. No automatic retry or fallback to an older native scope.

On approval only, one existing transport may be selected while the original
recovery flock is held. The typed positive ID, selected socket's peer, target,
console and deadline are checked during that call. No guest service is requested.
The outcome describes a past observation; it is **not** a transferable token or
evidence of Android device identity beyond the selected transport. In particular
it does not establish that the logged-in account owns the handset. No scope may
reuse it after the socket or flock closes. Business admission needs its own live
binding and independent helper startup/terminal evidence. This option is not a
workaround for quarantine, and never calls Appium.

### Ordinary protected Clone App run (candidate; no deployed coordinator)

The ordinary owned session does not consume the recovery nomination. After both
host pins and the internal helper verifier, it retains its own DeviceLease and
uses a separate, in-process `perform_run_resource` scope. Before prompting, a
production coordinator must reserve the independent sources for that run and
confirm readiness. No CLI option, JSON object or environment value supplies it.
After confirmation its binding must verify the selected transport **and** bind
the driver's actual downstream ADB connection, verify installed helper
identities, and arm an independent observer for start/exit and peer DELETE.
Merely sampling a second ADB socket does not establish that relationship.
The host selection remains open throughout the owned session; the live check
runs at the HTTP final send boundary and around terminal validation. A stale
binding may block even DELETE; the normal lifecycle then retains quarantine.

This checkout contains the coordinator but no enrolled station. Android
PackageManager signing/version APIs are potential identity sources for a
separately trusted provider, not ownership signals. A host child exit or
outer WebDriver acknowledgement is not the required device-side exit/peer
receipt. A future coordinator must be reviewed at both ends before dispatch;
these host hooks, fixture tests and the local prompt do not supply those facts.

### Isolated host build (unenrolled, macOS arm64, framework CPython 3.12)

From the reviewed checkout, choose a **new** directory in private scratch:

    python3.12 -I -S scripts/build_station_host.py "$destination"
    "$destination/workbench-host" --check-build
    PYTHONPATH=tests python3.12 -m unittest -v test_station_host

This builds a local review artifact, not a distributable station identity.
Do not upload the output: it includes local interpreter paths. No enrollment,
device connection, LocalAuthentication request, package install or change to
the current Python or shared services is part of the build. The host embeds
CPython, links the real attended extension as a built-in, disables site and
Python argument processing, and checks the mapped executable and a compiled
inventory of its staged payload before importing the official CLI. Only
protected run/retest with a profile and task are routed to that CLI. No
interpreter, guest-read, diagnostic-device or registration command is exposed.

The launcher is **not** the Python executable for the detached builder or
selection monitor. Both use the separate build-time worker, checking its
digest on the embedded path. The build check verifies neither station nor
attended built-ins are registered in that interpreter and runs the isolated
builder's argument parser. The Mac test also runs both official commands
without a linked custodian (stops before accessing operator state) and checks changed payloads
and extra import artifacts stop before execution. No handset result follows.

This private scratch layout is a build/test boundary, not protection against
a writer replacing a dependency after checking. A production distribution
needs a separately authenticated, immutable code installation including
framework, worker, libraries and payload. The public builder deliberately
does not link the independent custodian or populate enrollment. A
digest of this review executable is **not** an enrollment: inserting it
into the payload and rebuilding changes the image. For a real release the
final launcher pin must be covered separately by the custodian's verified
release process, not calculated from a running copy or a mutable sidecar.

### Enrolling the private launcher (not provisioned in this distribution)

The deployment owner of the original Mac must provide an independently
reviewed isolated CPython launcher. The resource custodian must separately
approve its single rev1 mapping and protected-session issuer. These are
required roles, not a claim that a signing service or launcher exists.
There is no CLI enrollment or fallback to a local file. No physical
identifier, public key material, private runtime path or grant belongs
in this repository. Two separate checks avoid embedding a digest of the
launcher inside that same launcher. Below, H is lowercase SHA-256 hex of
raw bytes; arrays use `station_deployment._encode` (compact ASCII JSON).

* Before building, pin the pair `(H(release PEM), scope)` in immutable
  `station_deployment._RELEASE_POLICY`. Scope is
  `H([*_DOMAIN, H(issuer PEM), resource digest, grant])`. The public
  set is empty and stops before launcher lookup, lease or prompt.
* After packaging, independently review the final image digest and the
  enrollment pin `H([*_DOMAIN, image digest, H(issuer PEM), resource digest, grant])`.
  The release custodian approves exactly
  `[*_RELEASE, H(release PEM), scope, image digest, enrollment pin]` with a
  detached SHA-256 signature. The release domain replaces the first
  protected-session tag with `workbench.station-release/1`. The
  statically linked `_workbench_release_v1.approval()` takes no arguments
  and reads only this pre-existing envelope; its contents remain untrusted until verified:
  a tuple of release public PEM bytes, scope, enrollment pin and signature
  bytes. It must never sign runtime measurements on request.
* Verify policy and signature against the measured image and recheck
  that image before initializing the station. Recompute both digests from
  its independent enrollment and require distinct public keys (DER, not
  just different PEM formatting). Release approval grants no activation.
  The public builder supplies the release reader, not the policy, signed
  envelope or independent custody provider. The verifier test
  signs the digest of a scratch build with synthetic keys outside that
  executable; this does not exercise private issuance or enroll the host.

The station ABI is a statically registered CPython built-in
`_workbench_station_v1`, not a Python module search or a new listener.
The loader requires isolated mode and checks the executable against the
kernel-mapped vnode and the approved image before initialization. Only
the trusted launcher may register this built-in. Its enforcement must
include the reviewed Workbench code, native libraries and process context;
hashing an interpreter alone does not attest those dependencies.

1. `enrollment()` supplies (resource digest, grant, issuer public PEM)
   from the original independent ledger. It has no device effects.
2. Under the actual lease, `authorize(body, deadline)` authenticates the
   invocation independently and returns a SHA-256 signature. The body in
   `_Deployment.reserve` covers the protected domain, enrollment, command,
   intent digest (normalized profile, task digest, limits, rule/issue
   digests and budgets), PID, lease generation, nonce, activation and run
   deadlines on the same host clock. Never blindly sign caller bytes.
   The activation domain is now `workbench.protected-session/2` (the
   release enrollment digest is unchanged). Its last field is the array
   `[workbench.held-lease/1, uid, dir_dev, dir_ino, lock_dev, lock_ino,
   state_dev, state_ino, state_ctime_ns]`, with a string tag and integer
   fields. Preserve nanosecond and inode precision. The issuer must compare
   this to its own view of the operator's live lock and active record.
   Never log this private tuple or accept the old shorter activation.
   A package-presence signature has a different domain. A durable
   per-lease intent is consumed even when the response is lost.
3. After verification only, `activate(body, signature, deadline)` atomically
   redeems this exact challenge for a same-process ticket. This is a
   bounded local handoff under the lease lock; no prompt, network or
   device work is allowed there. The ticket must enforce the original
   run bound and supply the live interfaces below. Ambiguity invokes
   `revoke_reservation(resource, lease, nonce, end)` on this host only.
   No new registration, retry or cross-attempt release is implied.

The linked station derives the lease root from the OS account, not HOME.
Before requesting a signature the held directory must match this root.
The owner checks the original descriptors, named objects, original active
bytes and a separate nonblocking shared-lock probe. A successful probe
means exclusion was lost; the original lock is never reacquired by this
check. Contention alone does not identify the owner. Rechecks bracket
activation, protect downstream operations and precede the clean decision.
These checks are additional vetoes, not proof of handset ownership,
continuous exclusion against arbitrary external mutation or authority to
replace a damaged record. No release enrollment is added by this change.

Synthetic issuer tests patch only the enrollment and host boundary; their
keys are transient. The pinned runtime cases use the real verifier and
reader process against an inherited local test listener, not a handset.
Neither test enrollment nor signature verification proves Android process
ownership or authorizes deployment of the detached driver.

### Locked verification and driver admission

Pre-lease preparation checks availability only. The local coordinator
factory takes an independently enrolled station, not a profile-selected
issuer. No such station is installed in this distribution, so the CLI
still stops before requesting attendance.
For an already authenticated channel, the protected branch reserves one
verification per lease. Its helper_authority exchanges carry a fresh nonce,
phase, resource, attempt, lease, current listener, user 0 and decimal transport.
The peer must independently check this scope and return that exact scope, the
approved authorization_ref and all three current components with version_code,
signer_sha256, installed_apk_sha256s and authorization_ref. Neither command
line arguments nor an echoed challenge confer this authority. Both reads
must agree with the pinned builds and the locked shell measurement. This
comparison covers identity, not process ownership or permission to stop.

#### Android inventory and peer lifetime libraries (not deployed)

The issued ticket calls the authenticated reader twice, each time with a
fresh 256-bit hex challenge. The reader calls FixedHelperInventory.readBound
with the remaining duration in nanoseconds (at most 15 seconds), not a Mac
clock value. Return the measured batch and the independently verified
per-package grant map as a pair. An echoed challenge alone is not trust.
Any incomplete read exhausts the attempt. Two equal batches are necessary,
not sufficient: the independent build check and pinned verification still run.

OwnedPeerWatch is for an already authenticated Android launch boundary
that holds an independently verified process-lifetime remote Binder of the
exact owned instrumentation. Arm in that process's synchronous callback
using the second batch challenge. UID and liveness checks are vetoes only.
The observer calls started/deleted on the same token at the actual inner
POST/DELETE acknowledgements. It records linkToDeath separately and checks
the token is dead at terminal. Close the watch in finally, even on abort.
This releases only the death subscription. It never stops a package.
Return the start/terminal maps as lifetime within observe_android. The Mac
joins them to the same handle, generation, transport, session, immutable
event prefix, independent exit and both stop/idle pairs. Neither Binder
death nor DELETE alone releases a lease. Mac and Android clocks are not
compared, and local lifetime samples do not enter public reports.

No trusted callback or process-lifetime Binder has been demonstrated for
the stock runner here. Do not use an arbitrary Binder, a PID or a wrapper
process as that token. No IPC endpoint is introduced. A compiled library
is not an installed reader, a first transport, or a production receipt.

#### Stock callback boundary and review-only companion

The pinned 8.7.3 `lib/uiautomator2-server/core.ts` starts a host ADB
subprocess for `am instrument -w` (382–403); its exit listener observes
that subprocess. The public types declare startSession and deleteSession
as Promise<void>. The driver catches a missing peer DELETE reply and
can stop packages by name (250–274). Neither is an instance-bound exit.
The 10.7.6 test manifest names AndroidJUnitRunner targeting the server;
neither of the paired APKs declares a service or provider, or bundles
the Workbench observer. This is a static surface check, not a claim that
no dynamic Binder exists. No supported authenticated handoff was found.
The product's owned_peer_session.mjs consumes launch/open/close/exited
from its owner; it is not a producer of Android observations.

`adapters/android/companion/ObservationAttempt.java` is a library for
separate review, not a new APK or part of the pinned driver. Allocate one
per independently admitted resource/lease/transport generation in a trusted
observer process. Invoke inventory for each installed_on challenge with
the remaining duration. Keep the signed grants separate. Never serialize
the attempt. Consume the second challenge once to arm OwnedPeerWatch only
if the exact owned remote token is already verified. A future controlled
test build would need to originate that token in its instrumentation
process and expose authenticated inner-session notifications to that
observer. It would require separate review, new artifact pins and
deployment authorization. There is no such producer or IPC registration
in this change. Never treat token death as both helper terminals.

**Offline observer build (test-only, not a runner).** From the repository
root with JDK 17, Android SDK 34 and build-tools 34.0.0:

```sh
python3 -I -S scripts/build_observer_aar.py --sdk "$WB_INVENTORY_SDK" observer-test.aar
```

The output must be new. This library has a test-only manifest, API 29
minimum for the caller check, no permissions, components or instrumentation.
The build checks the static manifest link and D8 conversion of the packed
classes. Neither check grants package visibility or establishes a device
session. Do not merge it into the pinned runtime.

The bundled 10.7.6 upstream source under
`references/appium-android/packages/uiautomator2-server/app` selects
AndroidJUnitRunner in `build.gradle.kts`. Its androidTestServer
`AppiumUiAutomator2Server.startServer` calls the singleton's start and
waits for a shutdown latch. `ServerInstrumentation.stop` counts down
in finally; this is neither remote process death nor a session-specific
DELETE acknowledgement. SDK 34 Context.startInstrumentation returns a
boolean, not an instance handle. The unmodified entry does not supply
an authenticated owner transaction to ObservationAttempt.arm.

The smallest missing integration is **inside a separately approved test
runner build**, at the actual server entry and session dispatch. Bind its
own lifetime token to the admitted one-use attempt via an authenticated
owner channel before serving, correlate actual inner creation and deletion
with the same session, and independently observe exit and both helper
terminals. A separate app, activity monitor or host subprocess cannot
supply that identity. A changed test artifact needs independent pin and
authorization review. No such channel or replacement is enabled here.

Run `test_android_inventory` below with SDK cmdline-tools/latest/bin/apkanalyzer
for the manifest and defined-class checks. The sequencing test uses no
Android process; its result cannot authorize or observe a device.

`adapters/android/FixedHelperInventory.read(applicationContext, deadlineNanos)`
is a library entry for an already trusted Android reader. It has no manifest,
permission request, IPC endpoint or installation step. The caller must bind
the original resource, current Android user 0 and active selected transport
to this lease independently. It must translate the remaining budget to a
local elapsedRealtimeNanos deadline, enforce its own timeout on blocking
Android calls and discard late replies. The library checks the process and
package user; the station still has to verify foreground user and stability.

For each installed() call, obtain a fresh batch, never a cached first reply.
The library brackets file hashing with PackageManager reads of the fixed
server, androidTest and Settings packages. Each row contains only
version_code, signer_sha256 and installed_apk_sha256s. The current single
signer must equal the sole history entry. Split installs, unavailable or
changed data, nonstandard paths and unreadable APKs stop the entire batch.
No APK bytes leave the library. Point samples do not exclude changes between
observations. No sample establishes ownership or permission to operate.

Only the independently activated station may join its existing per-component
authorization_ref to these rows after authenticating the live source. No
CLI/file importer or access expansion is provided. The Python verifier
validates both station inventories against the pins, carries the first
observed signer rather than copying expected signer values, and separately
requires the intervening shell measurement. It still requires a real station.

Host test with JDK 17 on PATH and JAVA_HOME set, WB_INVENTORY_SDK pointing
at the project SDK (platform 34 and build-tools 34.0.0), and
WB_HOST_DRIVER_RUNTIME pointing at the pinned Appium runtime:

    PYTHONPATH=tests python3.12 -m unittest -v test_android_inventory test_run_helper_authority

The SDK check compiles the real Android source and uses aapt and apksigner
on the three bundled artifacts. The JVM projection check takes the test
version 0 as a test input, not a reading of the empty manifest field.
Neither test executes PackageManager on Android or issues a grant.

Only the owned listener supplies remoteAdbHost, adbPort and suppressKillServer.
The reader consumes these internally. Before server startup the supervisor
also runs the pinned driver's own policy on the original and proposed envelope
in a network-denied child. The current driver rejects the latter
(driver_owned_endpoint_policy_unsupported). Even future option acceptance
is insufficient without independent enforcement of all downstream commands.
No POST or retry against the shared daemon is performed at either veto.

### Local read-only build witness (additional veto, not an issuer)

After the independent reserve/ready, attended nomination and bind/check, the
protected run requires a single fixed three-package measurement under the same
DeviceLease before yielding to ManagedAppium. The observer accepts no profile
path, user-supplied provider, command, APK or endpoint. It checks the retained
selection, same pinned local peer and actual transport ID of the measurement
socket. Both writes require the existing service-generation and lease send
guards. A failed or partial read consumes this lease's measurement slot.

Only foreground user 0 and a single base APK per fixed build are supported.
The shell-v2 response must match the ordered names, version codes 285/0/203
and exact hashes from driver-g0-three-component-contract.md, with clean EOF.
Artifact signer metadata describes the pinned bytes, not a live signing-lineage
or ownership attestation. No APK, path or unrelated package list is returned.
These samples are not atomic protection against a later install or process race.

The regular CLI still stops at helper_live_verifier_unavailable before prompting.
Independently, the local reader stops at guest_service_owner_generation_unavailable
before opening its peer: a kqueue notification is not a serialized owner gate.
In the repository snapshot, appium-android/packages/adb/lib/tools/system-calls.ts
setDeviceId appends -s and createSubProcess copies defaultArgs. That does not
bind every driver request to the retained transport ID. In the UiAutomator2
server core, a caught peer DELETE error and package-wide forceStop calls do not
establish ownership or an Android process exit. No such calls are enabled here.
The existing Node observer's native spawn/close events remain host facts only.

### Lease publication

For new device-lease/2 records, a clean state, a finished health row and a
positive lifecycle record are candidates. Their decision/requires_commit must
match the same private per-resource commit token. The owner synchronizes the
prepared state, ledger, lifecycle evidence and token before atomically renaming
the token under the flock. Recovery rechecks the token and synchronizes the
directory before accepting a visible commit. A lost rename or a prior token
does not grant reuse. The token is for the current generation only; a historical
report is not an admission source. Legacy exact clean records remain readable.

Provider waits use a private, non-inheritable AF_UNIX socketpair created inside
the acquired lease. The coordinator and client share a trusted process; this
establishes channel provenance, not device authority. There is no path/FD/URL
option, public listener or signing key. The product integration point is
`local_run_provider._installed_station`. Deployment must supply the independent
resource digest and grant, a bounded reservation per lease, live installed
identity reads and an observer of the actual POST/DELETE and Android process
events. A positive local authentication reply is not any of these. The
station must independently attest the kernel-selected
connection, constrain downstream dispatch, maintain that constraint until
release and revoke on EOF. Tuple/transport equality alone is insufficient.
The host exchanges bounded, sequence-matched reserve/ready, bind/check,
helper_authority before/after measurement, started/terminal, unbind and
release messages on that one stream. The channel never sends expected
session identity or HTTP nonces to the observer. Timeouts close it;
no retry and no late result. Waiting for a witness is outside the HTTP send
mutex; the last local deadline/revocation check and send remain serialized.
Binding exits precede any clean decision. Absence of POST bytes alone does
not release a quarantined transport or an unconfirmed binding exit.

The formal run/retest integration tests use a synthetic station and a
fixture WebDriver peer for the success case. They exercise the production
coordinator, real file lease, selected child listener and HTTP transport,
but model LA and driver policy. A separate Darwin test retains the pinned
driver validator and actual appium-adb read: it stops before POST. Neither
test grants ownership, imports a wireless transport into an isolated daemon
or makes package-wide force-stop safe.

### Isolated route A core adapter (not deployed)

The separate `--route-a-candidate` derivative replaces the two core session
methods and removes the standalone instrumentation spawn/stop methods.
It consumes one in-process owner handle for one exact server, ADB object
and proxy. A lost POST, changed object, incomplete DELETE or missing exit
never triggers a retry, process search, package stop or cleanup of another
session. Owner methods must enforce current transport and instance ownership
at actual dispatch; object identity alone is not that enforcement.

The review harness loads the transformed 8.7.3 JavaScript in a private
temporary copy. Its owner is synthetic. No trusted owner is attached by the
installed runtime; its pin, capability policy and session gate are unchanged.
An independent station must bind the child and peer to the actual lease and
provide live Android exit evidence before any production integration.

The detached owner must reserve the exact scope, peer handle and proxy
before launch, with an AbortSignal and an absolute performance.now()
deadline. Open must return ok=true, status 200, a nonempty sessionId and
the identical scope, instance and peer. Close must acknowledge that same
tuple and session. Cancellation during launch or open permanently prevents
promotion to live. ownedProgress is local recovery bookkeeping: began
means a call was entered, not that Android acted. Only the original owner
can reconcile ambiguity; the adapter never guesses a stop target.

The local station ticket must own a distinct ServiceGeneration, revoked
before withdrawing permission. Bind and nonblocking sends are serialized
against lease release, endpoint and ticket revocation in that order. The
station's current check must be non-mutating and must not reacquire its
generation lock. If reserve loses its result the station must reconcile
by the original resource and lease only (revoke_reservation); revoke
and release are separate outcomes. These requirements do not enroll a
station. An attended nomination or a selected-package-presence signature
cannot attest installed identities, ticket ownership or Android exit.

The dedicated WebDriver JSON client accepts bounded plain HTTP chunks
with strict CRLF delimiters and an empty trailer section. Extensions,
trailers, truncation and incomplete terminal framing are not admitted.

The verified reader copy belongs to one private attempt. Unbind, station
release and exit from the file lease precede reader disposal, even on a
measurement failure. Removal is fd-relative, checks the directory and
sealed entry identities, and never follows dependency links. The caller
waits at most one second; an in-flight filesystem operation may finish,
but the worker stops at its next checkpoint. An unsealed partial copy,
identity mismatch or failed removal is left for private inspection.
The sibling reader-*.pending record names the attempt-local directory
and its identity; it is neither a deletion capability nor a release receipt.
No later run sweeps or adopts it. Retain unmatched material for the
original workspace custodian. A cleanup error is reported separately,
without paths, and does not reverse the lease verdict.

### Detached peer HTTP adapter (not a station)

The review build includes owned-wire.js. A station must already own the
scope, instrumentation instance and two independent single-use local streams.
The adapter snapshots the exact 8.7.3 capabilities envelope and compares
its SHA-256 to the station's expected creation digest before launch.
The digest binds bytes, not authorization. It sends POST /session and one
DELETE for the returned downstream ID, with no endpoint argument, TCP
dial, automatic retry or redirect. Only complete HTTP 200 replies with a
usable W3C ID and a null deletion value respectively count. Even then the
separate matching instance exit is mandatory.

The host checks run the actual detached core against Unix socketpairs
with a scripted HTTP peer. These are not Android sockets or an issuer.
The independently admitted broker must still mediate every final device
send on the selected transport, own both ends of the handoff, observe
actual Android start and termination, and confine other proxy commands.
The normal server pin is unchanged; this adapter does not turn on a
physical run or expose a new profile capability.

### Selected transport side of the detached adapter

After both installed-identity checks and the independent build measurement,
the local selection scope constructs a PeerBridge only for a station ticket
implementing the peer protocol. The trusted host owns its two socketpairs.
It hands the child ends to the pinned core and pumps exchange(deadline)
on the selection thread, first during creation, then during deletion.
There is no general channel command, public endpoint or caller-supplied FD.

The ticket must supply peer_instance(endpoint, transport, lease, end) from
its actual observed launch: one opaque handle, the witness generation and
the expected creation-body SHA-256. Under the commit locks, owns_peer must
validate those same identities and, for HTTP, the actual connected stream
to that exact instance. A port number, package or process name is not proof.
These checks must be bounded, non-mutating and must not reacquire the locks.
An incomplete implementation cannot fall back to the old receipt path.

Each leg reselects the serial under the same foreground owner and checks
the returned transport ID before requesting the fixed tcp:6790 service
(8.7.3 session.ts DEVICE_PORT). Only one bounded POST and the DELETE of
its exact downstream ID are supported. No forward is installed. For now
the broker requires fixed length HTTP 200, not chunked or close-delimited
responses. It passes the validated body with fresh local framing, never
downstream headers. Peer deletion does not satisfy terminal observation.

When a session witness has a peer bridge, DeadlineHTTP checks the phase
before the outer send. After sending the complete create or cleanup request
it services one nested exchange on the lease thread, outside the send lock,
before reading Appium's reply. An early outer response or disconnect is
not authority to forward a nested command. Ordinary observations do not
consume either lifecycle stream.

The detached build also includes owned-routes.js. Its Appium BaseDriver
adapter accepts the expected creation envelope, scoped observations below,
and deletion of that exact outer W3C session. The inner UiAutomator2 session has a separate ID.
The adapter has no ordinary proxy, SDK discovery, install or stop commands.
It neither starts a listener nor grants authority.

Before child launch the host must retain PeerBridge.pipes() for the inner
HTTP requests and PeerBridge.dispatch_pipes() for two independent outer
dispatch records. Only the intended child gets the four corresponding ends
and the separate duplex observation_pipe() end.
Under the send commit, after the complete outer request is sent, DeadlineHTTP
writes method, route, nonce and both loopback ports to the corresponding
one-shot pipe. The router requires the complete matching record and EOF.
This joins the request to the lease holder's send; it is not proof of the
listener executable, an Android transport or a helper's ownership.

For a snapshot the independent start receipt must first match the outer
session. Each observation joins the outer session, operation, fresh request
nonce and socket ports to a request on the private stream. The broker
selects the same transport again under the existing generation and lease.
It accepts only:

* A foreground check for the fixed target and user 0. The proposed Android
  shell-v2 command reduces window display output on-device, requiring exactly
  one matching current focus and focused app, and success before and after
  for the user check. No raw dump or other app name is returned. This is
  a point observation, not pixel ownership. Unknown formats block the read.
* Once after focus, the two session-only element response settings. No
  Android Settings provider operation is involved.
* After a fresh focus check, the fixed package-only UiSelector inventory
  on the inner session. The broker checks every row and returns only the
  expected attributes and element reference. Appium's JSONWP alias must
  equal the W3C reference. A final focus check is required by ScopedObserver
  before publishing the flat XML projection or an assertion receipt.

There is no arbitrary shell, URL, global XML or screenshot. Losing a read
preserves quarantine and leaves the independent owned DELETE path available.
The fixed sealed socket budget still applies.

### Bounded detached navigation

The same private stream has a separate Navigate request class. Only a
deployment with an independently activated profile digest may use it.
The home selector and navigation limits are frozen from the exact bytes
hashed for that activation. They restrict the ticket; they do not grant
access. Observation-only sessions have no navigation scope.

At most one outward click is admitted from a freshly focus-checked target
inventory with one home marker. The element must be displayed, clickable,
enabled, and uniquely match a permitted selector. The request includes
the exact opaque id (no escaped or compound paths); no coordinates or
gestures are accepted. Only a different, non-home subsequent observation
can enable one Back, and the next source must still match that first
destination. A changed source disables Back. The two-second inventory
limit also bounds the final guarded device send. Consume before sending;
missing acknowledgement is not a retry opportunity.

For scoped trace v2, report.json page_evidence indexes the first snapshot,
first tap and Back by one-based event number in observed_trace.events.
The immediate tap follow-up and the later source consumed by exploration
are distinct reads. Retain both references; use the immediate link for a
confirmed observation only when the full page identities agree and the
path selector, dispatch and source/target records match. Otherwise the
association remains unverified, even with identical projected XML. The
CLI checkpoints completed exploration before Back so an interrupted read
does not erase the navigation or imply a return.
An observation refers to the inline label-free XML and its SHA-256; no new
read, image, or endpoint is involved. The portable HTML recomputes links
from the session-bound events, not the cached index. A confirmed action
without a following snapshot is not a page observation. Different-page and
home outcomes additionally require the matching exploration receipts.
The current home anchor says nothing about first-launch prompts.

During observed-home discovery, a single visible node can have a unique
resource ID and a separately approved content description or text. Rank
only its own unique selectors against the signed scope before dispatch.
An identical value on another visible node, even disabled or non-clickable,
disqualifies that selector. Keep the full risk check over the original ID
and labels. Null UI attributes are absent in the projection, not literal
strings. This adds no locator retries, actions or new profile grants; both
the fresh source check and the downstream scope check still apply.

The pinned Android driver normally implements Back via adb.keyevent(4).
The detached adapter instead uses the UIA2 server's session-specific
POST /back and /element/:id/click routes. Both require an HTTP 200 null
value on the owned inner session. These routes are present in the pinned
10.7.6 server APK; Android execution is unverified. A click acknowledgement
and a subsequent view do not establish that the click caused a transition.
The pinned host test exercises ScopedLegacyDevice.tap and rule_back over
real Appium routing with a synthetic signed station, synthetic Android
responses, and controls for scope mismatch, lost click reply, unchanged
home and destination drift. It is not a production CLI session.

With the pinned Mac dependencies, run
`PYTHONPATH=tests python3.12 -m unittest test_peer_bridge`. The router test
uses the pinned Appium Express server and BaseDriver with an ephemeral
loopback port and the detached UiAutomator2 core. It tests a healthy
lifecycle, a changed target, wrong client port and wrong nonce on either
operation, missing instance exit, a linked snapshot, foreign elements,
truncated inventory and lost final focus. The other pump test uses a synthetic
outer HTTP peer for early-response cases. Both use synthetic ADB, station
and instrumentation evidence, never a handset. An inner HTTP 200 does
not establish outer deletion or device exit. The pinned router is real;
the Android window format, shell-v2, element responses and exit events
are synthetic. The filter itself is also exercised on host awk. No live
Android command or physical foreground assertion is authorized by this test.

Deployment still needs the live issuer, instance and connection provenance,
a reviewed host to pass only these child endpoints and equivalent confinement
for actual application commands. The normal server admission check remains closed.
