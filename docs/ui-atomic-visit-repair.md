# S1 route provenance and atomic viewport inventory

This independent increment addresses review of public
`6e0622a281c2abd539c4e667f573e37d33132579`, equivalent to local
`5b40d76bb1fc7569b8da27be71b3916e80a9910d`, tree
`be80f21e8667a2ee3ad2ab57d931bc91616ba002`.
It contains no DRIVER candidate or private device material.

## Invariant

Global page/viewport observation and route-specific work are distinct facts.
A completed scroll proves global coverage only for its actual observation.
Completing a route's viewport work additionally requires the fixture worker's
actual source and destination stacks to equal that route, and depth to equal
stack length. The worker derives these stacks from executed navigation; it does
not echo a caller-supplied route. A depth-four receipt cannot complete work on a
depth-three route even when its page and viewport match.

The `viewport_observed` record now contains the entire observed control inventory,
matched exactly to the accepted terminal observation. Reducing this one durable
record adds all discovered controls before clearing route work. No separate
inventory append is required for correctness. Later per-control records retain
the existing action/limit semantics. Interruption before the atomic record retains
the pending viewport; interruption after it retains all not-yet-executed controls.

Conflicting evidence produces `journal_damaged` and exit 2 without discarding
previous global observation, route work or failures. Historical scroll records
without the new route/inventory evidence retain verified global coverage but
leave route work unverified and incomplete; replay never invents the missing
proof. Existing no-scroll logs and legacy report/compare formats are unchanged.

## Executed verification

Python 3.12.13 on macOS, actual isolated fixture subprocesses and anonymous pipes:

- Five new independent tests against the prior exact local source: three fail
  (route misbinding, post-observation SIGINT, missing atomic evidence); healthy
  navigation and post-inventory SIGINT remain positive controls.
- New source: all 195 offline tests pass, including the five new tests.
- In the deep/shallow/deep counterexample, Y has zero bottom-level clicks. A
  forged shallow route using the deep receipt preserves global P/1, shallow
  pending work and an earlier failure, and marks damage. Formal `rebuild-ui`
  returns 2 with the same JSON as the reducer.
- Actual SIGINT after the shallow viewport record and after the later y inventory
  both preserve y in frontier, with zero Y clicks and online/rebuilt JSON equal.
- The uninterrupted positive control clicks Y exactly once and clears frontier
  and route work. Missing/mismatched/badly typed inventories and conflicting
  depths produce partial reports rather than successful coverage.

Full S1 CLI matrix and legacy archive results are included in the handoff manifest.
No device, Appium, network test, new CI, independent approval or merge is claimed
by these offline results. DRIVER development remains a separate checkpoint.
