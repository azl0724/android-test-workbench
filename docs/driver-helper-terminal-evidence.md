# Driver cleanup: outer acknowledgement versus a releasable lease

**Separate Route A experiment (not admitted).** Build with
`python scripts/prepare_policy_driver.py --route-a-candidate --source UPSTREAM --output NEW_DIRECTORY`
from the pinned UiAutomator2 8.7.3 package. In the isolated runtime's
normal Node dependency layout, run
`node scripts/check_route_a_cleanup.mjs NEW_DIRECTORY`. The isolated variant
replaces the shallow/strict leftover cleanup and guest deletion methods in
both TS and shipped JS. It neither stops packages by name, kills by process
name, nor deletes sessions it discovers on a forwarded port. Helper presence
or an indeterminate probe stops startup; even two negative probes do not
grant the next launch. Unknown DELETE throws rather than returning a false
terminal confirmation. This change is deliberately not a deployment pin.

The ordinary ScopedLegacyDevice path still enters owned_session only under its
existing checks. There is no trusted lock-to-guest start capability or
independent peer DELETE/exit observation to hand this variant there. Keep the
Route A CLI guard. No APK input, install, clear, permission grant, or device
command was used to exercise the generated core; the host test invokes its
methods with synthetic process observations.

This is host protocol evidence, not a device admission. The byte-pinned
policy candidate is unchanged (`candidate_sha256` from
`workbench/driver_runtime_pin.json`). No new observer, installation, or
permission is enabled in production.

An Appium DELETE returning null proves only the outer acknowledgement. The
UiAutomator2 server can catch a peer DELETE error, continue stopping helpers,
and return normally. A stopped host PID does not settle that uncertainty.
After a sent create, release additionally requires an independently trusted
receipt for this lease generation, owned runtime endpoint and session:
both helper packages idle before claim; preflight touched only those idle
helpers; owned instrumentation start, peer create and delete; instrument exit;
both owned helper stops and independent idle observations at the end.
Mismatch, partial start, missing terminal state, or unknown dispatch leaves
the durable lease quarantined. A work error remains primary. No trusted live
terminal observer exists here: production returns no receipt, never accepting
a profile value, status response or log string as proof. The no-create path
still has no device-side session to clean up.

The outer cleanup transport generates a fresh random correlation value on each
DELETE. Its exchange is recorded only after the matching request was actually
sent, completed with a successful HTTP result and null WebDriver value, and
the terminal decision was persisted. The observer must independently see that
request on the same session and the peer delete for that generation, before
the process exit and helper terminal facts. Earlier work-phase evidence is
not reusable. Each of the two helpers must have exactly one owned stop and
then one idle observation. The helpers need not finish in the same order.

The optional host integration runs the pinned driver's create/delete **and**
the actual UiAutomator2Server start/delete, leftover cleanup, instrumentation
start/stop and termination wait. Only external transport, IPC, process/device
I/O and port plumbing are doubled. The fixture captures boundary observations
and the real Python lease records the decision on disk. Normal, swallowed peer
DELETE plus work failure, partial start, missing terminal observation and foreign
helper each run in a fresh Node process. The host fixture pauses after create
and resumes on the actual cleanup request; a separate premature-delete control
intentionally finishes before that request, and a reverse-stop control exercises
both helper completion orders. Upstream's preliminary force-stop may
target an already-running helper; the foreign-owner fixture detects that attempt
and never represents it as an authorized stop. This test does not resolve that
device-side ownership risk. Keep the separate production admission gate closed.

To reproduce with an existing isolated, pinned runtime and candidate, set
`WB_HOST_DRIVER_RUNTIME` and `WB_HOST_DRIVER_CANDIDATE` to their roots, use
the pinned Node on PATH and run:

```sh
python -m unittest discover -s tests -p test_driver_helper_terminal.py -v
```

The candidate must resolve its hoisted dependencies from the matching runtime.
Code, modules, candidate and Node hashes are verified before import. With no
candidate configured, the real-method test is skipped, not counted as executed;
the receipt and no-observer tests require no external packages.
