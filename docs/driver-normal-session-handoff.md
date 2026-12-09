# Normal run/retest: protected session handoff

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
- Helper verifier: independently obtain the installed identities and start/stop
  ownership of the fixed helpers under that same lease and before POST.
  `verify_preinstalled_helpers` has no live implementation; process-name signals,
  past component receipts and host code pins do not implement it.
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

This checkout has no deployed implementation of that coordinator. Android
PackageManager signing/version APIs are potential identity sources for a
separately trusted provider, not ownership signals. A host child exit or
outer WebDriver acknowledgement is not the required device-side exit/peer
receipt. A future coordinator must be reviewed at both ends before dispatch;
these host hooks, fixture tests and the local prompt do not supply those facts.

Provider waits are no longer arbitrary Python callbacks under the lease. The
internal verifier would have to supply a preauthenticated, attempt-exclusive
`RunProviderChannel` before lease acquisition. There is no path/FD/URL option,
listener or issuer in this change. A Unix socket or a positive reply is not
itself authentication. A provider must independently attest the kernel-selected
connection, constrain downstream dispatch, maintain that constraint until
release and revoke on EOF. Tuple/transport equality alone is insufficient.
The host exchanges bounded, sequence-matched reserve/ready, bind/check,
terminal/unbind and release messages on that one stream. Timeouts close it;
no retry and no late result. Waiting for a witness is outside the HTTP send
mutex; the last local deadline/revocation check and send remain serialized.
Binding exits precede any clean decision. Absence of POST bytes alone does
not release a quarantined transport or an unconfirmed binding exit.
