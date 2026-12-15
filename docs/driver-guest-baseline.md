# Lease-bound guest baseline (read only; not session admission)

### Reconcile an orphaned quarantine (original operator only)

`python -m workbench inspect-quarantine --guest-read-config PRIVATE_CONFIG`
has no ADB, service, session, clear, force or installation path. It acquires
the *existing* device lock without creating a replacement, rechecks the state
file identity and exact bytes under that lock, and saves a private sibling
audit snapshot of the recognized active record. Exit 2 means the quarantine
remains in force; it is not an application failure or a successful recovery.
A busy resource is not inspected. The selector locates evidence; it grants
no authority. Keep the snapshot private.

The legacy active record contains no writer attempt, final event digest or
operation log. Its modification time can corroborate an operator transcript,
but cannot authenticate the last writer or establish no session/helper
side effects. No transition to clean is implemented from this evidence.
Do not replace the state, change the selector, or treat an absent process
as a recovery decision. An unknown historical writer is not a permanent veto:
the alternative is a verified current handoff. The audit now records the
kernel exclusion check separately from current facts it did not establish.
It never polls shared services. While holding the existing lock it samples the
fixed IPv4 ADB port through macOS lsof, without connecting. For a single
current-user loopback listener only, it checks the exact Qt release, mapped
executable vnode and listener identity again. The audit stores categories,
not paths, addresses or PIDs. A no-match is “not visible”, not “not running”.
Two matching samples are not a continuous ownership proof. The Appium
runtime selects a separate ephemeral port; its persisted endpoint digest
is not a current session or forward inventory. A cooperative flock does not cover clients
outside Workbench. An Appium session list pertains only to the responding
server; an ADB forward listing does not identify its owner or whether another
client can replace it. The current helper reader returns presence (owner
unknown), not a restorable baseline. Until the original operator has trusted,
generation-bound observations covering the authorized resource, relevant
session/forwards and helper ownership under the same lock, retain quarantine.

### Current baseline review candidate (not an unlock command)

`scripts/review_current_baseline.py` is deliberately outside the sealed Host.
It exercises a **new observation**, not reconstruction of an old successful
DELETE. The original active state and unknown historical terminal remain
unchanged. Its private, exclusive-create audit is evidence of sampling only,
including if the process dies before the last sync or the owner withdraws.
There is no approval file importer, public socket, automatic cleanup or
transition to clean in this candidate.

The deployment side must independently bind the resource, deployment digest,
selected transport, four installed user-zero UIDs, complete sets of relevant
Appium and forwarding owner instances and their common admission epoch.
The sampler cannot choose the expected set. Under the original exclusive
flock a fresh nonce binds both rounds to the same state generation. Require
positive Android NONEXISTENT responses for four distinct, single-package
UIDs (server, instrumentation, Settings, Observer) and complete empty
inventories from **each** expected owner. Occupied, omitted, unknown, stale
or extra entries stop the attempt; never infer ownership from a package name.
The owner must freeze competing admissions for the full interval, invalidate
the generation on any change, enforce the original deadline at each actual
send, and bound all operations by the same deadline (at most ten seconds).
The validator checks elapsed time, not preemption of a stalled provider.

The missing live primitive is that continuous resource-scoped exclusion and
inventory across existing issuers, including shared clients. Neither an
empty new daemon nor the default-port snapshot covers those issuers. The
attended process-name scope also does not authorize the UID query. Do not
reuse its consent. The in-process test fixture exercises the contract, not
issuer provenance. No real-device reader is connected here.

For a later reviewed transition, keep the original lock and owner fence
through a **new** durable decision; never reopen from an audit alone. Bind
the prior bytes and state identity, current epoch, fresh attempt and final
measurements. Retain the prior unknown, and require a matching committed
decision on independent reopen before normal admission. On ambiguous
publication or loss of exclusion keep the veto. A separate ordinary
first-package observation still requires its own approval and cleanup.

Host checks: `PYTHONPATH=tests python3.12 -B -m unittest test_current_baseline test_lease_recovery test_role_probe`.

#### Collector contract (review only)

`scripts/baseline_collector.py:collect` now feeds this assessment from
the first-observation source triplet and profile/task pair, reusing the
product station loader, deployment generation and original lease root.
This is not a new Host command. Loading the signed plan identifies the
deployment; it does **not** authorize a query. In addition it needs:

* The independently measured binding and exact live owner set. Each inventory
  borrows the **existing** instance's admission lock, resource-scoped set
  (including unresolved and pending work), epoch and revocable lifetime.
  Its owner must serialize all admissions, retirements and set mutations
  with that lock. Never allocate an empty replacement set to stand for a
  legacy service. Every instance is locked before the first sample and
  held through both rounds and the durable audit. The collector never
  enumerates other targets or requests a session/forward change.
* Two dedicated preauthenticated local reader streams, under one independently
  authorized original-device selection lifetime. Each accepts only WBIQ and
  the digest of the challenge, pinned transport and fixed query digest. It
  returns WBIR with the matching digest, the fixed shell-v2 response frames,
  exit and EOF. This is not an arbitrary command channel. The reader must
  independently verify the expected transcript, its own authorization and
  the continuing selection at actual dispatch. Neither a Unix socket nor
  a correct echo authenticates the reader.

The original shared clients do not currently expose the first guarantee.
The existing attended helper-signals reader does not implement this second
operation. Do not send WBIQ to it or to ADB. A separately reviewed,
foreground-confirmed operation would cover only user-zero UID uniqueness
and activity state for the four fixed packages, twice within ten seconds,
on the original target. Withdrawal invalidates the generation and ends
collection. No installation, global listing, force-stop, or state reset.
Current test results cover local framing and inventory handling only:
`PYTHONPATH=tests python3.12 -B -m unittest test_baseline_collector`.

**Unenrolled guest preflight:** both configuration formats stop before the local
lease and connection with `guest_original_resource_authority_unavailable`.
The operator-issued selection records intent, not an independently verified
issuer-to-original-device binding. The commands below describe the layers;
do not retry on the phone to resolve this host-side hold. See
[distribution and authorization findings](driver-darwin-distribution-audit.md).

### Optional exact bundled peer (host validation only)

For narrow-config preflight only, `--guest-qtscrcpy-peer` selects the ADB
**inside** the upstream QtScrcpy 3.3.3 arm64 release. It neither supplies a
server address nor changes the resource authorization check. The default
remains the original pinned SDK. There is no fallback between them. The
[release asset](https://github.com/barry-ran/QtScrcpy/releases/download/v3.3.3/QtScrcpy-mac-arm64-Qt6.5.3-v3.3.3.dmg)
has SHA-256 `f3d69030129277a1b86aab28086442deb4c23c20e6af0ea68313c1b553b2e0e3`.
Only three archive members are pinned (Info.plist, QtScrcpy executable,
bundled adb), not the whole application's code signature. The installed ADB
must also pass strict all-architecture Google signature verification and
match the kernel-observed accepted peer's mapped executable vnode. This is
not the standalone Google platform-tools distribution.

### Explicit software reader deployment (not a session enrollment)

The sealed host accepts a narrow config, never trust material. Its two exact
argument shapes after the executable are:

* `inspect-quarantine --guest-read-config CONFIG --attended-launcher-component`
  (one user-0 launcher read, retained Qt selection, original lock, journal and
  native presence; exit 2 even when observed); or
* `run --package com.pengyou.cloneapp --guest-read-preflight --guest-read-config CONFIG --output DIR`
  with optional final `--guest-qtscrcpy-peer`. This separate operation requires
  a cooperating service owner. The shared server supplies no such generation;
  do not retry it to establish ownership.

Use the existing private station link contract. The resource digest must
match the approved exact selector. The grant is
`software-local-test-v2:reader-v2:` followed by the lowercase SHA-256 of
the independently maintained current ledger revision's exact bytes.
The digest is not authority. The approved release binds the final image,
resource, station public key and grant. The existing two distinct software
points are sealed for that policy. A reader grant never authorizes a session,
nor does a session grant authorize a read. Deployment check status
`reader_only` intentionally does not pass session admission.

Before lock acquisition, `reader_registration.py` writes a private exclusive
`reader-<SHA256(body)>.request` in the operator lease directory. The exact
compact JSON array binds task, issue, package, read and peer type, resource,
revision grant, image, pin, policy, SDK path digest, fresh attempt nonce and
absolute local monotonic expiry. Under the lock a second request binds the
first digest to the fresh lease key or recovery lock/state stamps and digest.
Both rounds and observation share one 30 s ceiling. Component presence also
retains its earlier 25 s ceiling. A new attempt needs new decisions.

The existing current-record and scope approvers must independently reconstruct
and check those bytes against the live ledger, operator selection, deployment,
approved reads, expiry and held generation before authorizing. No blind
signing. The private sibling `.approval` must contain in order a one-byte
length and DER ECDSA/SHA-256 signature over `WRC2` + body, then the same
encoding over `WRA2` + body by the other key. Replacing or removing a response
invalidates subsequent checks. This is local continuity, not atomic revocation
of already dispatched device work. No issuer, production pins, approvals,
resources or automatic signer ship in the public build. Source-mode attended
recovery remains a distinct existing diagnostic, not proof of enrollment.

For the rev1 handoff the dispatcher has corroborated the owner's selected
resource; this is human-readable evidence, not a decision the local process
can authenticate. Before any lock or connection the dispatcher must bind a
fresh attempt to the exact selected resource, revision, issue, package and
read-only operation, independently of the caller's profile. A Play listing
selects an application distribution, not a device, signing-key baseline,
installed version or grant to start a session. Test the currently delivered
version separately from historical regression artifacts.

`resource_receipt.py` is a recipient-side host primitive, **not** an
enabled reader. It verifies a signature over the fixed package-presence
operation and a fresh local lease challenge, checks expiry again after
verification, and reserves the nonce durably using the lease's exclusive
creation primitive. Its tests use disposable synthetic issuers. The CLI
does not accept signed blobs or verification keys from users. Production
still needs the authenticated dispatcher handoff before acquiring a lock,
an independently provisioned issuer identity, and a lock-bound reply from
that issuer after it compares its own resource record. Any future read must
use the same unexpired lease and be confined to that single target package;
the earlier multi-helper baseline is not the authorized operation.

The internal `owned_session(..., guest_transport=broker)` branch acquires a
real DeviceLease, then calls `broker.claim(immutable_ticket, absolute_deadline)`. The trusted coordinator
must return the authorized serial, current lease key, positive numeric ADB
transport ID, a deadline-aware factory and the service owner's single-use
lifetime object (one ServiceGeneration for all sockets of that generation).
The owner revokes it before replacing its service. Each nonblocking send and
revocation use the same lock. A kqueue sample alone has no such authority:
without a participating owner the macOS reader stops before opening a socket.
The factory must produce fresh connections to the
**same authenticated, already running server instance**. A server restart must
invalidate that factory. Serial/transport IDs alone do not authenticate a peer.
There is no profile/CLI option for supplying a socket, command or broker.

The reader uses the [AOSP transport-ID selection protocol](https://android.googlesource.com/platform/system/core/+/6ce44041b58fc588f9906e550082b85f1097a981/adb/client/adb_client.cpp)
and raw shell-v2 stdout/stderr/exit frames. The only queries are the registered
runner for the fixed Server target and individual pidof queries for the three
fixed packages. No whole-device inventory, PID persistence, mutation or retry.
Each fresh socket selects the authorized serial and returns its transport ID
on that very socket before the query. ID drift stops before sending shell
bytes. Service frames are submitted once nonblocking, under the lease
release/finish lock, with a final generation and monotonic deadline check.
The deadline starts before local lease entry; an expired late broker result
cannot dispatch. This is not a hard timeout for arbitrary filesystem I/O.
No PID reported is a point observation, not proof of idleness; any pre-existing
PID is unattributed. Permission, transport or malformed-response failures leave
the lease quarantined. Neither an empty listing of processes nor package
identity verification can promote this read-only branch into a session.

The original operator separately reported the expected runner, no Server/Test
PID reported and pre-existing Settings of unknown ownership. Those facts belong
to a returned lease. They are not executable input. A help-command exit 255
without an exit-info listing is not a permission diagnosis or an exit receipt.

Run `python -m unittest discover -s tests -p test_guest_baseline.py -v`.
Tests use real locks and local socket pairs with synthetic guest replies. The
production coordinator socket factory, guest launch-generation identity and
independent termination tied to that session's DELETE remain outstanding.
Do not start a helper to test this reader, infer guest exit from a host child,
or return a trusted terminal receipt from baseline data.

## Explicit Mac CLI read-only preflight

`python -m workbench run --package PACKAGE --device-profile PROFILE --task-config TASK --guest-read-preflight --output OUT`
or `python -m workbench retest --report REPORT --issue ISSUE --device-profile PROFILE --task-config TASK --guest-read-preflight --output OUT`
(supply matching rules for an assertion retest). No serial or server address
override. The private bound profile selects the device; the OS, not the
profile, identifies the accepted TCP peer. Each connection must belong to
the same user, same executable vnode as the pinned SDK adb and same process;
a kernel watch invalidates the scope on exit or exec. Only IPv4 loopback 5037
is contacted, under the lease, with no discovery, server autostart or restart.
The serial-specific ADB selection returns the transport ID used for all reads.
Read success publishes classifications only, returns the read-only lease and
exits 2 (no UI test). Communication or identity loss after locking quarantines.
This is distinct from session admission. Linux CI skips the macOS kernel-peer
test; the synthetic Mac test uses isolated ports and a test executable pin.

## Original operator: generate the narrow configuration instead of a UI profile

First use the original operator's adjudicated one-line serial selection (private
regular file owned by that operator, no links, mode 0600), pinned SDK location
and an existing operator-only output directory. Do not pass a credential,
device ledger or raw device report. This offline initializer does not enumerate
devices, select a default, create an authorization or contact a server:

    python -m workbench init-guest-read --serial-file "$PRIVATE_SELECTION" --sdk "$SDK" --output "$PRIVATE_DIR/read.json"
    python -m workbench run --package com.pengyou.cloneapp --guest-read-preflight --guest-read-config "$PRIVATE_DIR/read.json" --output "$OUT"
    python -m workbench retest --report "$REPORT" --issue "$ISSUE" --guest-read-preflight --guest-read-config "$PRIVATE_DIR/read.json" --output "$OUT"

For a business-assertion retest supply its original matching rules as usual.
The generated file (0600, no overwrite) binds only this package, task, read
operation and CTO decision. The SDK digest is independently pinned in code.
No home anchor, agreement, component-ownership claim or session permission is
generated. The operator, not the file format, is responsible for issuing the
selection from the authorized resource record. In preflight the pinned server
must select the serial and independently return that same serial by transport
ID before any guest query. This is a transport binding, not device attestation
or evidence of exclusive ownership. Unknown/mismatched binding stops and
quarantines the lease. A successful preflight still ends with exit 2 and zero
UI actions. Session execution does not accept this read-only configuration.

### macOS 37.0.1 provenance (host investigation, no device or service I/O)

The platform payload pin entered local history at `c4e9f182578b6b85bd1b40f4828aee14910b0a82`.
The preserved reference has 12 regular files: NOTICE.txt, adb, etc1tool,
fastboot, hprof-conv, lib64/libc++.dylib, make_f2fs, make_f2fs_casefold,
mke2fs, mke2fs.conf, source.properties and sqlite3. All twelve installed
payloads match. The extra installed regular file is SDK inventory package.xml
(revision 37.0.1); it is not a runtime binary. The preserved adb is a separate
inode, so it cannot substitute for the running image's vnode identity.
Only for the read-only preflight, the installed payload must reproduce the
original full release tree pin after separating that single bounded,
non-executable inventory record. Validate its package/revision and the
installed adb's strict all-architecture Google code signature in that case.
Session/toolchain pins and kernel peer checks stay unchanged.

[Original cask manifest](https://github.com/Homebrew/homebrew-cask/blob/bb4b2aebdeb719308d9f2c0c2f5f0c4480879f4e/Casks/a/android-platform-tools.rb)
records Darwin archive SHA-256 `7d009f4fb1a70ecaa52937ef4d68f5180c9578e9502fb985f000b50e01b4c9e2`;
[revised manifest](https://github.com/Homebrew/homebrew-cask/blob/2c260110e51e945fb97bf7ec263db3c1d9a6d6ae/Casks/a/android-platform-tools.rb)
records `ee39ad5967e95c2a07f04dbcbde96b1a0c916ba376096db5d2f498b7727a5d1d`.
The independently retrieved Google versioned ZIP matches the latter. Nine
binary file digests differ from the preserved payload; the two adb signatures
have different signing timestamps but identical arm64 and x86_64 CodeDirectory
hashes. This is not an approval for either arbitrary same-version builds or
the revised archive: only the original pinned payload is accepted. The older
ZIP itself was not obtained; historical archive digest is manifest evidence.
