# Instrumentation launch: what the host can attest

`scripts/instrumentation-child-observer.mjs` observes a local child; it has no
device API, process discovery, signal, lease-release or session-create method.
Under an already acquired device lease, arm one empty server slot with the
device key, lease key and session correlation. Record the exact unstarted
wrapper at the return of `adb.createSubProcess`. Wrap only its actual start
submission in `observeStart`: Node's paired synchronous child-process spawn
diagnostics must identify exactly one identical new native object. A wrapper
assignment does not establish provenance. If the pinned Node runtime does not
emit that pair, retain unknown. Capture the resulting native
child handle synchronously after submitting `startInstrumentationProcess()`,
before awaiting it. The generated observation generation is independent of PID.
An already occupied slot, overlapping claim, substituted wrapper, reused handle
or missed spawn is not evidence of ownership. Failure or ambiguous close does
not reopen the slot. Consumers must retain the unknown state on crash or timeout.

The host fixture runs the fixed driver's launch method and its real
`teen_process.SubProcess` when the existing pinned host candidate is supplied.
Only the child executable is a local Node fixture, not adb. Its actual OS spawn,
PID and Node child close/exit status are observed; even a verified host close
with code 7 is a host fact, not successful instrumentation, peer DELETE,
Android process death or permission to release. With no candidate the CI test
exercises the same observer using a native Node child directly.

Run: `python -m unittest discover -s tests -p test_instrumentation_observer.py -v`.
The real host lease excludes a competing claimant. With no independent device
terminal the fixture leaves the lease quarantined. Correlation fields are not
an authenticated transcript. No production callback, lease ordering, package
stop or approved candidate bytes have been changed. Before enabling the path,
the managed launcher needs a reviewed channel from the actual call site plus
an independent, lease-bound Android baseline, instrumentation generation and
exit correlated to the downstream DELETE; pre-existing or unattributable
helpers must be left untouched. Do not convert this host record to a receipt
from `helper_terminal.trusted_receipt`.
