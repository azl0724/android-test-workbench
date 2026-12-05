# S2: independent schema-1 static HTML slice

Base: `0eadc6b9e08bda2056dcfafe6d5f64bb0895fd0b`.
Renderer extracted from `bbc36093b0adf41b3157f500c39ee07ac97d817a`;
its stacked parent and DRIVER/S1 implementations are not dependencies.

## Contract and entry

Opt in with `python -m workbench run --package PACKAGE --html-report`, or
add `--html-report` to the existing retest invocation. These commands retain
their existing device behavior; this slice does not grant device access.
The host API is `write_report(folder, data, html_report=True)`.
By default the original three files, schema 1, run/retest options and exit
semantics remain unchanged; compare is untouched. Run defaults remain 12/3/40.
Rendering happens before publication and participates in existing rollback.

HTML is a standard-library-only projection of a trusted schema-1 report, not a
new event validator or proof of execution. Passed / (passed + failed) counts
unique business cases with explicit final decisions only. Navigation reachability is separate; discovered pages,
operated controls and receipts are not additional business cases. Blocked,
unknown and not-run statuses never enter the denominator. Empty denominators
say “无可判定用例”. Planned/unexecuted overlapping counts are not added twice.
Original statuses and evidence notes are preserved, not inferred from exit 0.

Dynamic text is escaped, with a CSP disabling scripts and external resources.
Escaping is NOT redaction: environment, input, errors and receipts can contain
private values. This is a local report, not automatically a public artifact.
Screenshots are not loaded, embedded or verified, including external references.
Their content is not verified. Referenced, existing regular PNG files under the
current run's evidence directory now receive download links after the checks
below. Missing or unsafe references are explicitly listed. Existing Markdown
evidence links retain their original behavior.

## Verification scope

Synthetic host tests cover mixed/empty denominators, discovery vs operation vs
assertion, navigation exclusion, blocked/unknown/not-run, immutable inputs,
HTML escaping and resource tags, opt-in byte compatibility, write/render error
rollback and the formal run entry with a host-only failing device factory.
Existing offline tests and the three immutable archive comparisons are retained.
No test needs a device, Appium, credentials, network or a model call.

This slice does not implement S1 v2, driver admission, screenshot validation,
automatic redaction, replay generation, permissions/dialog handling, cross-app
navigation or new business assertions. Historical simulator CRUD/replay results
remain bound to their original sources, not this candidate. Browser visual
review, physical-device acceptance and independent review remain outstanding.

## Actual host verification

On macOS arm64, Python 3.11.16 and 3.12.13 each ran
`python -m unittest discover -s tests -v`: 126 tests passed (113 baseline,
13 added). Each also ran `scripts/verify_comparisons.py --output OUTPUT`:
fixed-shelf / fixed-help / crash-repeat exits 0/0/1; archive hashes unchanged.
The initial new entry test incorrectly compared the (exit, path) return tuple
with an integer; corrected the test to inspect exit and reran both full suites.
No device, simulator, Appium session or browser visual check was run.

## H01–H05 revision contract

Supersedes the initial attempt-count denominator and no-links policy above.
Fixed synthetic vectors: commit
`7bc255146c30504998ac5755e5262d15a68f9ddb`, original blob
`3993f530af4f4a0780930c1b66e0b124835b397d`.
Only its H01–H05 objects are copied into the test fixture. The test-only adapter
maps explicit synthetic verdicts to schema-1 aggregate statuses; it is not a
production adapter, execution receipt or proposed production schema.

The real schema-1 producer in `workbench/rules.py:run_rules` emits the uniform
attempt status, or `mixed` for heterogeneous attempts. HTML now counts each
`rule_id` once using that explicit aggregate status. Passed/failed require
nonempty, consistent attempt statuses. Missing final status, mixed attempts,
contradictory final status, absent identity or conflicting duplicate identities
remain unknown. Exact duplicate rows are idempotent; original attempt details
are retained. No majority vote, last-attempt selection or implicit pass is used.
Blocked, not_run and unknown are separate case counts; navigation stays separate.
Unknown/mixed does not erase recorded failed attempts or issues.

Production gaps: schema 1 has no general terminal decision that supersedes a
mixed result, no universal auto/manual provenance, evidence-domain marker,
completeness marker or failure-attribution field. Missing metadata stays unknown
or absent; HTML does not manufacture it. If a future producer needs a final
decision overriding mixed attempts, the minimal extension is an explicit
case-ID-bound decision with its evidence references and aggregation policy,
plus validated source/domain metadata; that extension is not implemented here.
Synthetic source/page/control/path/attribution fields remain visible in the
original case record without asserting they came from production.

Evidence references come only from this report's top-level, case, attempt and
issue records, never a directory scan or an artifact_manifest claim. The caller
supplies the run root; write_report supplies its current output directory.
Only evidence-relative PNG paths with regular, singly-linked files and PNG
signatures are linked. Absolute/external paths, traversal, ambiguous URL syntax,
missing files, symbolic links at every child component, hard links and non-PNG
files stay missing_or_unsafe_evidence. Directory-descriptor no-follow opens
avoid check-then-open symlink races; nonblocking reads avoid FIFO waits.
Names are URL-encoded and HTML-escaped. Images are not embedded; links download.
This checks file existence/type at rendering, not screenshot authenticity,
ownership or immutable content. Keep the report and evidence directory sealed
after rendering: later filesystem replacement is outside static HTML's control.
No link is emitted without an explicit run root. Escaping is not redaction.

H01 reproduction on parent cd83abf: 1/2/3 auto-read attempts yield respectively
2/3, 3/4 and 4/5; revised output is 2/3 (66.7%) in all three cases. H04 parent
emits no links; revised output links only the actual local evidence/ok.png.
H02/H03 retain a zero denominator; H05 compares original JSON/Markdown bytes
with HTML disabled/enabled. The default CLI, JSON and Markdown producers and
compare semantics are untouched.

Revision verification: macOS arm64, Python 3.11.16 and 3.12.13 each passed
136 tests (126 prior tests adapted to the corrected counting contract, plus
10 vector/edge/producer tests). Both archive runs returned 0/0/1 and unchanged
input hashes. H04 additionally exercised the formal write_report HTML path.
No device, browser visual review, production final-decision extension or
independent review was executed in this revision.

## PR #14 limited review repair

Reviewed remote parent: `b32fcbadb9127187d5e0be847d7fcbe64e3c90d2`,
tree `f615f1f6ded53a7667283eb171a4f16c517e16fc` (equivalent local source
`368cd537f9eb9bab8a0e2430da49d8e96ac013ad`). Only this HTML slice changes.

Navigation projection now binds a complete generated rule definition to the
configured `rule_hashes` fingerprint, the generator's package/path/anchor ID,
exact generated name, navigation-only path and final page-anchor assertion.
A `nav-` prefix alone proves nothing; modified rules, including a handwritten
business assertion retaining a generated ID, remain business cases. Definitions
come from current exploration suggestions or the CLI's actual loaded rules,
passed only to HTML rendering (also available to retest). This recognizes the
deterministic generator contract, not authorship or an authenticated origin.
Without a matching definition/hash there is no inferred navigation provenance.
Generic historical schema-1 data still has no universal provenance field.
No JSON, rule format, issue classification or compare semantics are changed.

Configured IDs absent from coverage receive HTML-only `not_run` rows with
`configured_rule_without_coverage`; the original run error is displayed separately.
They are not business passes or failures. Covered IDs are not duplicated and
the input report remains unchanged. Missing metadata is not reconstructed as
an executed attempt or an invented final decision.

On hosts lacking directory-descriptor/no-follow support, valid-looking local
image references show `platform_safe_evidence_open_unavailable`, with no link
and no fallback path open. JSON/Markdown publication and original exit codes
remain intact. The file/path/PNG checks still apply on supporting hosts.
The compatibility test removes `O_DIRECTORY` through a host replacement;
it is not an actual Windows execution or a screenshot-content verification.

Regression evidence: the three new formal-entry scenarios failed on the reviewed
implementation (two assertions and one `AttributeError: O_DIRECTORY`). The
navigation scenario uses real `explore` suggestions and `run_rules` with a
synthetic host device, not a fabricated coverage row. The repaired run reports
two successful navigation attempts, zero business denominator; its modified
handwritten assertion reports one business case. The startup failure preserves
exit 2 and lists the configured unexecuted rule. The missing-flag case preserves
exit 1 and all four report files, with original three files byte-identical to
HTML-disabled publication. Exact-definition mismatch, immutable inputs,
configured-minus-covered and no-new-suggestions replay are also checked.

macOS arm64 Python 3.11.16 and 3.12.13 each pass all 140 offline tests (including
H01–H05) using `python -m unittest discover -s tests -v`. Both run
`python scripts/verify_comparisons.py --output OUTPUT`: 0/0/1 and unchanged
archive input hashes. No Windows host, device, Appium session, visual inspection
or independent approval is claimed. This is a review candidate, not S2 acceptance.
The added byte-comparison test initially omitted the same synthetic evidence
from its legacy output directory, changing Markdown's existing-file links.
After copying that evidence into the comparison fixture, both full suites were
rerun; no legacy report behavior was changed to satisfy the test.

## Persistent classification and interrupted validation repair

Reviewed remote parent: `eaa3edab1946f8cc14efe8885172da454bb6262a`,
tree `94944f4b03ace1fdae947e77cafbf4ef102fb591`; local equivalent
`a6ccc10148f44cf37f58ee08184ac32522392f90`. This section supersedes the
previous HTML-only ephemeral classification and missing-coverage assumptions.

Schema remains 1, with two additive producer fields. `rule_classifications`
maps each configured rule ID to `rule_hash`, `kind` and
`source=validated_rule_definition/1`. The hash is the full, unchanged existing
rule fingerprint, including an explicitly supplied timeout. Classification
uses the validated definition's navigation path/anchor identity and exact
generated name independently of timeout spelling: omitted/default 5 produces
the same navigation kind, but different full hashes. A genuine handwritten
assertion retaining a nav-prefixed ID stays business. This is deterministic
semantic classification, not authenticated authorship or screenshot proof.
No raw rule input values are added to reports by this extension.

Both initial HTML and default `write_report(folder, data, html_report=True)`
read the same persisted, hash-bound classification. New rendering does not
depend on freshly discovered suggestions or the ephemeral `rule_definitions`
argument (retained for API compatibility). Absent or conflicting classification
is explicitly unknown: original verdict and attempts remain visible, but a
passed/failed attempt of unknown type is not a business denominator member.
Legacy explicit `assertion_kind` declarations without producer hashes retain
their declared meaning. Synthetic business vectors now explicitly declare that
type rather than relying on the old missing-type-means-business assumption;
the H01–H05 expected counts and positive cases are unchanged.

`validation.execution_started=false` proves no rule execution was entered.
Only that explicit fact permits configured-minus-covered rows to be `not_run`.
Missing or true execution_started with missing coverage is
`execution_extent_unknown`, not proof of no execution. The rule runner supplies
completed per-rule coverage and issues to the CLI before starting the next rule.
KeyboardInterrupt inside an attempt retains earlier completed attempts and
issues, adds an unknown interrupted-attempt outcome, publishes the snapshot and
propagates the interrupt. The CLI preserves exit 2 and the original interruption.
This is in-process graceful interruption retention, not crash/fsync durability.

Three formal-entry counterexamples fail on the reviewed parent: explicit default
timeout misclassification, default report reconstruction without current
suggestions, and first failed rule followed by interruption in the next restart.
Healthy controls cover unchanged/modified navigation identity, successful manual
business retest, intact input, old unclassified results, and all rules completing.
Windows missing-capability downgrade and legacy archive semantics remain covered.
No device, Appium session, real Windows or independent approval is claimed.

Local verification: macOS arm64 Python 3.11.16 and 3.12.13, each 145 offline
tests passed; each archive verification returned 0/0/1 with unchanged inputs.
Tests use synthetic host devices and real CLI/report file publication only.

## Unified evidence-boundary review matrix (parent 7a0ba84a)

Exact reviewed parent: `7a0ba84af401015aea220f5f571f1a061b380cdd`, tree
`5cbdc153abdea4d47b7a188eedc6964cc4d67dcb`; equivalent local source
`b428dac9e7ba41bf811025dbba512e161f92596b`.

This repair supersedes reliance on display names for navigation identity.
The generated package/path/final-anchor ID and actual validated steps determine
the type. Name and timeout are presentation/timing fields, not business assertions;
the full original fingerprint still includes both, with no rewritten input.
Changing the actual assertion under the same ID still changes classification.

Coverage now carries its own exact rule hash and assertion kind. Default HTML
reconstruction checks the 64-lowercase-hex SHA-256, configured hash, classification
receipt and coverage binding. Explicit type conflicts in coverage or attempts,
missing row bindings, invalid hashes and unrecognized sources become unknown;
no source silently overwrites a contradictory declaration. Original attempts
remain visible. Legacy explicit type declarations without producer hashes retain
their existing declaration-only semantics. These hashes bind report records,
not an external signature or proof of device authenticity.

An assertion mismatch is a fact before evidence collection. KeyboardInterrupt
during screenshot/evidence capture carries that failed record to the batch
snapshot, with a missing-evidence/interruption note. An interrupt before any
assertion observation remains unknown. Ordinary capture errors preserve failure
without masquerading as a user interrupt. A later context cleanup error retains
the interrupt and earlier issue separately; even a suppressed interrupt yields
CLI exit 2. This does not add device lifecycle admission or crash durability.

Issue `attempts` now counts actual records, not requested repeats. The separate
`planned_attempts` appears on coverage and issues. Partial three-repeat retest
with two records and one observed failure retains exit 2 and failure evidence;
the unchanged compare entry accepts the internally consistent counts and reports
reproduced but incomplete, rather than a counter contradiction.

| Matrix | Required observation |
| --- | --- |
| Earlier three cases | default timeout invariant; CLI/default rebuild same type; prior failure survives next restart interruption |
| Screenshot interrupt | one pass + one observed fail gives 1/2, one issue, interrupt, exit 2 |
| Capture/cleanup neighbors | ordinary capture exception retains fail; capture interrupt plus cleanup error retains both |
| Name × timeout | original/renamed × omitted/explicit 5: navigation 2, business empty |
| Binding conflicts | empty/short/nonhex hashes; row hash absent/wrong; opposite explicit type: unknown, attempts retained |
| Interrupted retest + compare | planned 3; actual 2; valid 1; failed 1; no count contradiction; exit 2 |
| Existing positive contracts | handwritten real assertion, default rebuild, H01–H05, Windows-capability downgrade, legacy archives |

All four new test groups fail on the reviewed parent (nine failing subcases).
The first compare fixture initially lacked a required synthetic version; it was
corrected without changing compare's validation. Verification is host-only;
no device, Appium, real Windows, visual review or independent approval is claimed.
macOS arm64 Python 3.11.16 and 3.12.13 each pass 149 offline tests; both archive
runs retain 0/0/1 and unchanged input hashes. Earlier regression tests are retained.

## Missing-binding and pre-session plan repair (parent 40fbccaa)

Reviewed remote parent `40fbccaabf1959262fce1ed87b279b16130b6fe9`, tree
`4263db93055aa4d9e450c8345dd29f884183981f`; equivalent local source
`2ec19c9565bb607c29f5a8c81ef61cebefe2b712`. Only HTML projection, its tests
and this document change; execution/compare and old archives are untouched.

Modern producer evidence is recognized by field presence, not whether a map
still contains a particular ID: top-level hashes/classifications, execution
state, generated navigation suggestions or any coverage row's hash all prevent
legacy fallback. Removing or corrupting one binding does not authorize the
weaker legacy interpretation. Every executed row still requires all three
matching hash bindings, a recognized classification source and consistent type
declarations. Valid evidence for another failed case is evaluated independently.
Original attempts and issues are preserved without mutating the input.
Only reports with none of these producer markers and consistent explicit type
declarations use the historical declaration-only path. No renderer can prove
the provenance of a report after all evidence and provenance markers are erased.

A missing coverage row is not an executed row. When `execution_started` is
explicitly false, an ID with a valid configured SHA-256 and matching recognized
classification receipt can be shown as a plan without inventing a row-level
execution hash. A navigation plan is displayed separately: navigation plans 1,
navigation attempts 0, business cases/attempts/denominator 0. A handwritten
business plan remains not_run. Missing/malformed receipts stay type unknown;
IDs still present in either configuration map remain visible as pending rows.
This exception applies only to synthesized, unexecuted plans, never supplied
coverage rows or execution-started/unknown runs.

Parent reproduction: two new groups fail while the true-legacy positive passes.
Updated matrix checks complete 1/2 → missing classification 0/1 → missing ID's
top hash still 0/1, explicit navigation attempt conflicts, stripped modern
envelopes with row/navigation evidence, input/attempt/issue preservation, and
actual default write_report publication after JSON roundtrip. The formal CLI
pre-session failure uses a real generated navigation definition and no device;
it is compared with a handwritten assertion and damaged receipts.
macOS arm64 Python 3.11.16 and 3.12.13 each pass 152 offline tests; archive exits
are 0/0/1 with unchanged hashes. All prior matrices/H01–H05 and the Windows
capability replacement remain covered. No actual Windows/device/Appium/visual
test or independent review is claimed.
