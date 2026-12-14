# Private ADB foreground host: scope and reproduction

This increment owns a **host-only** ADB service under a live DeviceLease.
It grants no device access. It does not replace the verifier in run/retest or
supply a generation to the read-only shared-service path.

### Sealed listener for the detached peer path

An inherited loopback listener is not exclusive. On the tested Mac, a
child-only network-inbound deny rule still let a second local client through
the inherited listener. The peer-capable ticket path instead queues 38
private Unix stream connections before spawning ADB. The socket pathname
and temporary directory are removed before launch. The local SDK's
proc_pidfdinfo must show the exact queue size and no incomplete connections
before passing the listening FD. The host verifies both directions of
the connected socket handles against exactly one descriptor in the live
child, and separately checks the pinned mapped executable. Opaque kernel
handles and paths stay local. An extra queued connection, unsupported
native check or exhausted pool stops the attempt without a TCP retry.
This counts one-shot streams, not just simultaneous descriptors: 5 for
version, retained selection, build measurement, pre-start pair and session
creation; at most 4 additional slots for first transfer, Observer launch,
its retained channel and Runner launch (capacity only, no new operation
authorized); 27 for the measured short observed-home flow; 2 for cleanup.
A retained channel still costs a slot and closing it does not refill the pool.
Ordinary reads and actions cannot consume the last two connections. The trusted
bridge reserves them for DELETE and the post-exit sample. This is finite headroom for
a short observation/round trip, not a budget for unconstrained traversal
or proof that Android acknowledged cleanup.

The pool is fixed, not general network isolation from hostile same-user
code. It does not protect against a compromised launcher. The binding
sent to the measurement child is an attempt tag, not a dial address,
resource identity or authority. The appium-adb reader has no direct
network or SDK execution path. No synthetic TCP endpoint is added to
the session capabilities. Existing non-peer host trials retain the
loopback path. Both retain the same outbound, discovery and write bans.

    WB_TEST_OWNED_ADB=1 PYTHONPATH=tests python3.12 -m unittest -v test_sealed_listener

This tests the pinned Google child without a device. With pinned local
runtime dependencies it also exercises normal run/retest with a Python
ADB protocol fixture, a synthetic ticket and the detached reader, stopping
at driver_downstream_transport_unbound. This is not wireless selection,
instrumentation or a production session. Rebuild the checkout-local native
extension with python3.12 -m workbench.build_attended before deployment.

### Existing loopback host trial

On Darwin arm64 with the existing pinned Google platform-tools distribution,
an existing private ADB identity and the project Python:

    WB_TEST_OWNED_ADB=1 PYTHONPATH=tests python3.12 -m unittest -v test_owned_adb

The opt-in test uses a temporary lease directory, never the device lease
directory. The production module accepts no listener, command, server address,
provider, credential, or generation from an environment variable or CLI.
It verifies the platform-tools tree against driver_toolchain_pin.json and the
adb bytes against the original payload in driver-darwin-distribution-audit.md.
The owner passes the **listening** socket on a fresh IPv4 loopback port to
the pinned executable via -L acceptfd:<fd> server nodaemon. It retains the
listener for the lifetime of the child. A child-only sandbox prohibits
outbound connections, new binds and file writes. No key provisioning.
The real host test uses host:version. Its 0029 is the protocol revision,
not a build identity or evidence of a transport. The internal bound_run
path now opens the owner only after the independent coordinator, locked
resource and attended selection gates. It selects by the locked serial
on that listener, obtains a fresh transport ID and requires a second echo
from the same child before the fixed three-build read. The socket tests
exercise this path with an isolated Python peer, not with a device.
No fallback to the shared server is allowed on the owned path. The
current child denies outbound connections: it cannot contact a phone.
The current pinned capabilities lack an endpoint; even a successful
measurement alone cannot proceed to Appium.

## Fixed build evidence

Darwin arm64, 37.0.1-15733141, strict all-architecture Google signature.
The adb help identifies -L, acceptfd (listen only) and the USB-only scope
of --one-device. In the pinned arm64 slice (otool -arch arm64 -tvV):

* 0x10001cee8–0x10001cf0c: mDNS and USB init are conditional; the reads at
  0x1000c8fc0 and 0x100090620 compare with the complete string "0".
* 0x10001cf14–0x10001cf50: ADB_EMU=0 skips init_emulator_scanner.
* Set ADB_USB=0, ADB_MDNS=0, ADB_EMU=0 on this child only. No global
  changes. Reject a missing pin, unavailable sandbox, wrong accepted peer,
  changed lease, terminated child or stale callback. The accepted socket
  must resolve to the launched PID, uid and mapped pinned executable vnode.

## Boundaries

The installed server pin and the detached measurement pin are distinct.
After reservation and attended selection, before starting the foreground
owner, the run/retest binding builds a private reader copy from the
verified runtime. It checks the original runtime, Node and server candidate,
the three bundled APKs against the role-specific digests, and the extra
reader tree (1cef496d138bd72ecc63229489b818cd8ec0ff9cd7f612ab91bcdb9a8f6ec0d8).
The child loads that UiAutomator2Server core with its one constrained ADB
object. Only the fixed measurement goes through its shell; the parent still
owns both sockets and checks the exact command and reply. No registration,
instrumentation, or authority is obtained from constructing this object.
ManagedAppium still rejects the detached copy in place of the installed
candidate. The separately pinned child has its own signed path below.

Host reproduction with the pinned dependencies above:

    PYTHONPATH=tests python3.12 -m unittest test_owned_adb_boundaries.OwnershipBoundaryTests.test_detached_reader_core_in_both_entries

That case has a synthetic station and transport. It measures the fixture,
stops at the endpoint policy, and checks the changed-transport case separately.
Without an enrolled station the normal CLI stops before reservation.
Signer metadata describes the pinned artifacts only, not installed identity.

The endpoint is not a per-client authentication mechanism. Do not enable
outbound access on this host trial. A device-capable successor needs
exclusive access to the listener, independently authorized original wireless
selection, and enforcement at the actual driver command transport (including
instrumentation, clones and implicit server start), not a second connection.
The current policy_caps.mjs rejects adbPort, remoteAdbHost and
suppressKillServer. Merely adding these fields would not constrain
setDeviceId (-s) or catch a transport replacement. The protected candidate
and its runtime pin are unchanged. No guest POST, helper operation or
terminal verdict follows from a host response.

For the existing measurement path, the retained and measurement sockets
are polled again under the send locks. The original measurement deadline
bounds handoff, while the same generation remains required after handoff.
A successful lease decision now needs a matching single-link commit seal:
the extra link persists through rename and directory sync. A visible token
with a pending link is provisional even if a lifecycle record mentions it.
The next opener re-syncs before relying on publication. Legacy unbound
clean records stay intact for independent recovery.
Two hard links are synced before the seal is renamed. After removing the
pending link the original writer must sync the directory while the veto link
still exists. A new process never removes a veto. If the pending unlink
is interrupted the writer may reconcile only that same inode, token and
link layout under the original flock. A failed confirmation leaves the veto
even if restoring active fails read-only. The last unlink publishes an
already authorized release: loss of that unlink on crash is conservative.
An interruption after publication remains a command error. A fresh opener
still verifies the single-link seal and re-syncs before admission.

### One downstream operation, not session admission

For a prepared run/retest, the locked selection now carries the fixed three-APK
read through the pinned appium-adb ADB.shell in a separate Darwin child.
Its adbExec transport uses a private socketpair; there is no SDK subprocess,
network connect, server restart or user-selectable command in that child.
The supervisor compares the complete request with its own listener, decimal
transport ID and fixed script. It sends only its own constant via the existing
guarded second connection, after verifying the service peer and matching the
transport returned by tport. Only validated package/version/digest rows go
back to the reader. The digest round trip checks delivery, not ownership.

The test peer supplies synthetic APK data. To run on the pinned host, set
WB_HOST_DRIVER_RUNTIME and WB_HOST_DRIVER_CANDIDATE to the verified trees,
then run unittest discovery. The detached lifecycle fixture resolves the
Appium peer dependency from that runtime only in the test process.
No private SDK or guest is needed by the protocol tests.

This does not bind the remaining UiAutomator2 calls, instrumentation or
helper termination. With fixture authority and a healthy measurement the
session gate still reports driver_downstream_transport_unbound before POST;
without independent authority the earlier helper_live_verifier_unavailable
remains. Neither the reader nor its stdout supplies that authority.

### Detached Appium host lifecycle (review candidate, not enrollment)

The same detached tree now includes the Node entry script. On Darwin
`owned_appium_child.launched` verifies both trees and Node, then passes
an already-listening ephemeral IPv4 loopback FD to the pinned Appium
server under the lease and service locks. The child inherits the reader
sandbox (no outbound, bind or file writes). It does not invoke the SDK.
The parent checks the child listener PID. Loopback is not authentication:
two private dispatch pipes bind actual client ports and nonces, two carry
the fixed peer exchanges, one serves observations and one orders lifecycle
requests. Two further one-shot pipes carry router receipts, not Android
evidence. Each closes before the corresponding outer HTTP response.

The station ticket must implement launch_peer(endpoint, transport, lease_key,
deadline) as a bounded initiation returning a fresh opaque handle. The
independent peer_instance observation must identify that same object and
generation with the exact peer payload digest before the first transmission.
After the inner DELETE reply, observe_peer_exit(deadline) must independently
return the same handle, generation and **inner** session id. No expected id
is passed to that observer. The separate outer SessionWitness remains
mandatory. A lost callback is uncertain, not permission to retry or stop by
package. The station retains responsibility for its own pending instance.

Immediately before launch and again after matching the independent exit
observation, the bridge reselects on a fresh stream of the same generation
and verifies the held transport ID. A fixed shell-v2 query brackets the
expected instrumentation registration and server/test pidof checks with
Android user 0. Only a complete match line, zero exit and EOF pass. Busy,
unreadable or ambiguous results veto the handoff. No PID is logged, no
Settings process is queried or stopped, and no stop command is issued.
These are point samples, not proof of absence, causal ownership or exclusion
between samples. Neither replaces the station's independent launch, ownership
and terminal evidence.

For observed-home deployments the activated ticket must also expose
`observe_android(op, deadline)` for `started` and `terminal`. Missing
support blocks before local confirmation. Return the actual instance and
endpoint objects, lease verification key, integer transport, generation,
inner session and observed event list (fields `instance`, `endpoint`,
`lease`, `transport`, `generation`, `session`, `events`). Include the
same six startup events in both samples. For terminal append
`[peer_delete, generation]`, exit and both helpers' independent stop/idle
events. Never supply an outer dispatch, expected session or HTTP nonce.
The pinned child records the accepted method, nonce, port, outer ID and
inner ID after the corresponding core operation. The coordinator joins
these sources; SessionWitness checks the result against the actual client
exchange and prior start. Neither a child exit nor a missing observation
can fill an Android event. No receipt values are written to public reports.

    PYTHONPATH=tests python3.12 -m unittest -v test_peer_bridge

With pinned dependencies the sandboxed host test exercises the real child,
Appium router and detached core. The resource authority, observations, ADB
and Android responses are synthetic. This is not the installed driver, an
approved station, Android instrumentation or a physical screenshot. The
normal CLI gate remains closed pending an enrolled source and review.

### Explicit observed-home run and retest

The protected entry recognizes an optional task `start.mode` of
`observed_home` alongside the existing anchor. The task digest, mode,
invocation, device profile and navigation scope enter the independent
station activation. Neither the task nor the profile enrolls a station.
The current release has no enrollment. The stock route A is unchanged.

* For a discovery round trip, request one action, at least two pages and
  depth one or greater, no rule file. The live page must contain a unique
  home anchor. The explorer intersects its own safe links with the signed
  navigation scope. Only a different page can lead to one guarded Back.
  The report links both dispatches and compares the final observation
  with the initial home; causation remains unverified. A missing or
  mismatched return gives exit 2. No screen pixels are captured.
* For a single positive assertion, use zero exploration actions on run,
  or retest the matching historical business issue. One attempt only;
  verify the home anchor on the same snapshot as the assertion. No
  restart, force-stop, launch, scrolling, writing or alternate transport.
  Tasks without this mode retain their existing restart semantics.
* The detached launch additionally requires an activated deployment,
  sealed service, two matching helper observations and bound capabilities.
  Each HTTP connection checks the actual accepted socket's owner and
  mapped Node image before sending. A child receipt alone never substitutes
  for an independently observed instrumentation lifetime.

    PYTHONPATH=tests python3.12 -m unittest -v test_observed_home

With the pinned host dependencies on Darwin this drives the actual CLI
parser and execute function, lease, private build, sandboxed Node child,
Appium routes and lifecycle ledger. The test substitutes toolchain
validation, local confirmation, enrollment, Android transport and station
observations. Its trace is not independent device evidence. The finite
connection budget is a ceiling; exhaustion must not open a fallback.

### Reading a private observed-home report

Only the protected observed-home mode attaches `observed_trace` to
`report.json`. It records the session fingerprint and **observations**,
not unique pages. Each completed, package-guarded inventory includes
the before/inventory/after dispatch IDs, the existing page fingerprint
and inline UTF-8 XML with its SHA-256. This is a flat structural projection:
node order and four recognized boolean flags only, no element handles,
labels, selector strings, bounds, raw page source or pixels. The digest
of this reduced XML is not a page identity. Read the report privately:
other sections can contain application labels. Failed checks use the
same observations rather than making an extra source or screenshot call.

An acknowledged action links the last complete observation and the next
complete observation, if any, by sequence. Missing action replies do not
establish non-dispatch. An interrupted observation after a confirmed Back
leaves the confirmation intact and the following page unknown. A home
match records a check, not the cause of the transition. The coverage
Markdown presents that order separately from business verdicts. This is
in-memory reporting through CLI finalization, not crash recovery.

For a tap or Back, `execution_unknown` in this trace records a full local
write of the inner request to the selected transport without confirmation
of the whole action. The dispatch ID is the enclosing Appium request, not
a new action. `inner_acknowledged` records only whether a valid inner
reply was observed before the failure. Even a valid inner reply does not
replace the outer receipt. Partial writes, preflight failures and shutdown
do not synthesize this record. Its absence is not proof of non-dispatch;
never retry on that basis. There is no inferred destination or extra read.

On an interrupted navigation, the report can recover a completed action
from the same open journal. It checks a bounded, contiguous interval after
the semantic cursor: one matching semantic intent, one matching HTTP action
intent and one synchronized HTTP terminal for its exact dispatch ID, session
and command (including the element digest for a click). This also requires
the matching inner acknowledgement, full send and HTTP 200/null evidence.
A duplicate terminal gives no confirmation. Recovery dispatches nothing
and never marks the next page as home. An explicit pre-send veto is
`not_sent`; an attempted write of uncertain length is `execution_unknown`.
Secondary journal failures are recorded by phase and type, separately from
the original interruption, without exception text or private paths.
If interrupted between file synchronization and the in-memory sequence
update, the writer synchronizes the same flushed row again before advancing
the cursor. This never replays an action. A registered intent interrupted
before transport entry has no physical dispatch ID. A known Back failure
keeps its product reason separately from an accounting failure.

An entered observed-home run or retest also writes `observed-home.html`
in the private report directory. Open it offline from `coverage.md`.
The single file includes guarded inventory request IDs, links on each
acknowledged action, expandable structure XML and its SHA-256. It does
not copy selectors, labels, exception text or raw session IDs. It reports
only this restricted mode's single expect receipt, if linked to the same
session, page and inventory; it does not calculate a business pass rate.
Treat even these fingerprints as private. A failed admission with no trace
has no session page.

The session fingerprint in `cleanup_status` joins the observation to the
actual post-lease result, not a provisional file. DELETE, helper terminal,
server shutdown, lease disposition and command exit are distinct. A later
local cleanup error need not reverse a committed lease. A missing destination
remains unknown even when Back was acknowledged. The HTML is a view of
the report, never an authorization, release receipt or recovery input.
