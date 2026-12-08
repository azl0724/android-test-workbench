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
