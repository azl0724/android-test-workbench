# Installed launcher identity: read scope, not session admission

### Attended component-only commit (separate candidate)

On macOS run `python3.12 -m workbench.build_attended` at the checkout root
after switching trees or interpreters. Use that same interpreter for the CLI.
This compiles the checkout's source for that ABI, checks imports in fresh
processes before and after local publication, and never calls the authorization
or device methods. Do not copy an extension from a different checkout.
An interpreter import failure is not a CLI observation. The component path
maps a missing extension to component_native_unavailable; only the actual
receipt indicates whether the guest request was sent.

`inspect-quarantine --guest-read-config PRIVATE --attended-launcher-component`
uses the existing recovery flock, pinned server and retained selected socket.
Its dedicated native confirmation authorizes one MAIN/LAUNCHER component query
for the fixed package, only for user 0 when sampled current before and after.
The package filter, numeric user and component-only output mode are arguments
to Android PackageManager itself. There is no package inventory, dumpsys,
version/label lookup, launch, alternative reader or Appium fallback.
An exact positive component is evidence for that lookup, not a successful
launch. Empty/ambiguous/error output does not establish package absence.

Approval does not commit. The local decision mutex orders accepted cancellation,
single-use consumption and one nonblocking send. The send is not retried even
on a short write. The audit distinguishes `not_sent`, `possibly_sent`,
`committed_unconfirmed` and `confirmed`; these describe the guest query, not
the host transport selection. After commit, local cancellation closes the
local socket and suppresses unconfirmed fields; it does not revoke device I/O.
External owner, console and Android user checks are observations, not a
distributed lock. The native extension must be built for this exact candidate;
an older module missing `perform_component` does not trigger a prompt or query.
The older identity option stays separately fail-closed with stock ADB.

**Component audit format:** only this option creates a private, exclusive
append-only JSONL journal (`workbench-component-journal/2`). Before selection
or authentication, the intent record and directory entry are synced. Intent
means “may send; unconfirmed”, not that a request was sent. A `received`
checkpoint proves only that the query was committed. A positive journal
candidate contains a salted SHA-256 commitment, **no component and no positive
decision**. Appending or syncing it is not publication. Only after sync,
binding/attachment checks and read-back may the CLI release its matching
private result receipt on stdout. Failure receipts contain no component or
opening nonce. Even loss or tearing of a negative appendix cannot turn the
earlier candidate into an observation. Stderr is a human summary; exit 2
continues to mean quarantine retained.

Receipt v2 adds private timing to the original receipt (v1 remains readable).
Times are monotonic microseconds relative to intent preparation. Each stage
retains its last entry. Positive timing is sealed with the candidate before
publication; the interpreter still requires the exact matching commitment.
Failure timing is diagnostic only. Selection send/reply refers to the host,
not the package query. native_call marks invocation of perform_component.
In this fixed extension the third pending check is in the semaphore loop
after evaluatePolicy; native_poll_guard and native_poll_return delimit its
latest Python recheck. A signalled wait still goes through the loop guard.
After the loop and affirmative reply check, native_final_guard marks entry
to the last console and current checks, before _consume. It is neither a
send nor evidence of visible UI. Older traces lack this marker.
The API does not attest visible UI. No new authorization, retry or timeout
extension follows from these fields.

Receipt v3 retains v1/v2 reading. The private timing block adds:

* `parts_us`: [count, total, maximum] per host operation. Before/after
  checks include nested peer/listener work. These totals overlap; do not
  add them to the native guard total. `source_error` preserves the innermost
  measured phase and allowlisted exception class, not exception text.
* `native_us`: null when no native snapshot was taken. Native timestamps
  are relative to the start of the native policy check, not to intent.
  `can_enter/return` and `evaluate_call/return` bound API calls. The
  callback records `reply_seen`, `reply_at`, `ok`, and domain/code;
  -1 for an unseen time or Boolean, domain 0 none, 1 LAErrorDomain,
  2 NSOSStatusErrorDomain, 3 other. It has no operation or Python handle.
  The lock-owning thread freezes this observation before invalidation.
* `wait_count/total/max` measure only semaphore waits. `guard_count/total/max`
  measure signal, pending and console checks after each wait. A signalled
  wait can still end in a failed guard without consumption. Neither API
  invocation nor a reply proves that a prompt was visible. A missing reply
  is relative to this snapshot only. The original 25 s limit still applies.

Only a build containing the native recorder can supply the scalar block.
The offline Darwin test calls the recorder with synthetic replies and never
evaluates a real authentication policy.

Keep the original CLI stdout in the private task, including its terminating LF.
The receipt is canonical ASCII JSON plus one LF, written as binary bytes,
independent of `PYTHONIOENCODING`. Capture a dedicated stdout pipe/file
without text decoding or re-encoding. The CLI flushes any prior buffering
before one unbuffered write; it checks the byte count and never retries.
If delivery fails, stderr reports the proven guest-send phase, not a positive
result. Never repair a partial receipt by appending a newline.
The supported offline interpretation is exactly the function used by the CLI:

    from workbench.component_journal import interpret
    outcome = interpret(journal_bytes, original_stdout_bytes)

A journal alone, a v1 record, a truncated or foreign receipt, malformed
journal tail, or unmatched candidate is never proof of success. With no
receipt a complete `received` checkpoint still yields `committed_unconfirmed`.
A matching negative receipt can preserve the more precise live failure even
if its journal appendix is lost. The pair is private evidence from the original
trusted process, not a signature, new credential or permission to query again.

Neither publication nor cleanup uses a source pathname, rename, hard link or
unlink. Only the original exclusively created inode is written and closed.
A name lookup is a diagnostic association check, not a capability to edit
anything. On detected replacement the CLI reports `component_audit_detached`;
do not trust the replacement at the old name. The recorded device/inode identifies
the live object for comparison, not a persistent authentication credential.
An external actor can still move/delete its directory entry: the journal does
not promise availability against an actor able to remove its evidence.

The operator needs the current user's launcher label and component, package,
version name and long version code. These fields do not require a clean
transition, starting the activity, instrumenting the app or claiming helper
ownership. Resource and transport authority still apply to the read itself.

The Android library in `adapters/android/FixedLauncherIdentity.java` uses
PackageManager lookups restricted to one package, and MAIN/LAUNCHER resolution
without launching. It returns the alias component and resolved label, not a
guessed application label. Missing package visibility, ambiguous launchers or
an observed package change are not successful observations. It is **not** a
new on-device installation path.

The host projection in `workbench/identity_observation.py` is intended for
a trusted coordinator which already owns the recovery lock and a scoped
reader. It validates a fixed result shape and discards the sample if the
binding changes. Neither a ReadBinding nor a callback authenticates anything;
do not load them from operator files or expose them as CLI flags. Rechecking
them around a read is not a substitute for service-owner checks at send.

Unattended integration requires (1) an independent existing dispatcher
mapping the handoff to the resource and granting this exact identity operation,
(2) a service owner which binds the existing transport generation and
serializes revocation with dispatch, and (3) a permitted reader for the
foreground Android user. The existing recipient signature format covers
package presence only. No CLI trust root, input schema, wire command,
permissions, quarantine flags or session rules are changed here. These
components are not wired to a live device pending those inputs.

### macOS attended mode (review candidate, not device admission)

**Local defensive revision:** the stock ADB attended dispatch path stops
before transport selection and authentication. A retained stream binds the
destination, but the host has no compare-and-send operation serialized with
both service-generation and recovery-state revocation. The flow below
describes the candidate protocol tested on synthetic peers, not a live route.
Its extra final guard detects revocations during console verification; it
does not close the later guard-to-send race. Timeouts after entering the
write are reported as possibly sent (or frame sent after a complete write).
The fixed shell projection buffers results on the guest until the final
current-user and matching version samples; these are not continuous monitors.

`inspect-quarantine --guest-read-config PRIVATE --attended-installed-identity`
uses the existing recovery flock and independently bound fixed-package channel.
The file names a selector, not an authority. The selected transport comes from
the pinned service on the retained socket, and the person must recognize that
target in the system prompt. No selected channel means no prompt. No subprocess may
authenticate on behalf of the reader. The complete operation, including
channel acquisition and the human response, has a 25-second monotonic budget.

The Objective-C CPython extension stays in the lock-holding interpreter.
Build for that interpreter on macOS (development build, **no installation
on Android**; do not ship an unreviewed or unverified binary):

    INC=$(python3 -c 'import sysconfig;print(sysconfig.get_path("include"))')
    EXT=$(python3 -c 'import sysconfig;print(sysconfig.get_config_var("EXT_SUFFIX"))')
    xcrun clang -bundle -undefined dynamic_lookup -fobjc-arc -I"$INC" \
      adapters/macos/mac_attended.m -framework Foundation \
      -framework LocalAuthentication -framework SystemConfiguration \
      -framework ApplicationServices -framework Security -o "workbench/_mac_attended$EXT"

A new LAContext and a fixed localized reason are used per operation. The
Apple callback can only wake its own waiting call: it cannot dispatch on a
worker thread, emit a transferable approval, or access the channel after a
timeout. The lock-owning thread checks the console and binding while waiting
and rechecks before consuming the single-use operation. Authentication does
not replace the channel's independent source binding and send-time revocation
guard. Apple does not return a signed transcript of the displayed reason.
The Python consumer assumes trusted code in the interpreter, not resistance
to a malicious module or debugger in that same process. Do not enable a real
device query without a reviewed deployment and verified channel implementation.

`inspect-quarantine --guest-read-config PRIVATE --read-installed-identity`
now reaches the optional reader **inside** the original exclusive flock. The
only production lookup currently returns no dispatcher: a private audit records
`not_dispatched / identity_dispatcher_unavailable` and the command exits 2.
When provisioned, an independently authorized provider would receive the fixed
operation, resource digest, fresh recovery nonce and deadline. Results are in
the private reconciliation record only. Even a successful identity sample
leaves quarantine intact and does not authorize a business session.

The attended option instead retains the selected host socket inside the flock.
It does not treat transport selection as package-read consent. The fixed
operation is restricted to Android user 0, conditional on that user being
current; the host does not discover a user ID from host:tport. One shell-v2
request uses explicit user 0 for launcher resolution. It checks current user
before and after. These are samples, not continuous Android user monitoring.
Only an explicit literal ActivityInfo label is reported as observed. One
package-scoped launcher candidate, the exact package version section, both user
checks, clean shell exit, EOF and unchanged binding are required for either
outcome. A missing, null or resource-only label gives `partially_observed`,
`fields.launcher_label: null` and CLI/audit reason
`identity_partial_launcher_label_unavailable`. Ambiguity or malformed output
gives no fields. No second socket, APK retrieval or fallback.
