# Original-operator directory build (review only)

This is a macOS software test build, not a hardware enrollment or a release.
The original operator and OS are trusted. A directory key is readable by
that account; this does not promise non-exportability or rollback resistance.
Never archive the site, its inputs, overlay, linked image or build logs.

## Creation and private builds

Use isolated arm64 Python 3.12 with `-I -S`. The positional inputs to
`scripts/bootstrap_local_first.py` are the existing original reader config,
journal, component receipt and a new absolute site below a private directory.
It requires the original confirmed component and derives the initial-only
grant. Creation is exclusive: retain an incomplete directory for inspection,
do not reuse it. The compiler builds a local Security.framework tool.
It creates four fresh P-256 software keys, persists each in a 0600 file and
reopens each to compare its public point. No system-store enrollment occurs.
Only the three Owner roles belong under `local-first-keys` next to a future
Owner in a 0700 deployment. Keep `release-only` apart from that deployment.
The terminal receipt `material.json` binds SPKI fingerprints and input
digests. It explicitly says approved=false.

* Prefix the same arguments with `observer-request` for the sole unsigned
  scope preimage. The reviewed release decision and actual signature are
  separate. Only the existing verified Observer builder accepts that proof.
* For an unsigned private Host link, prefix with `link-only` (Apple checks)
  or explicitly `link-development-first` (local development checks), then
  append a new overlay directory. Apply the overlay to a separate private
  copy of the same sources. Use `scripts/build_station_host.py --link-exchange`
  with the corresponding `inputs` or `development-inputs` directory and
  a fresh output. There is deliberately no intent, client or peer in this
  link-only snapshot. The result stays non-executable. No chmod step.
* Full staging separately requires console `bind-first` on the matching
  input directory with a verified exclusive port, no assumed page or motion.
  Use `measure-first` / `overlay-first` or `measure-development-first` /
  `overlay-development-first` only with the corresponding reviewed digest.
  Build Owner via `scripts/stage_custody_owner.py` with `build-directory-first`
  or `build-development-first` respectively. An empty public preview is
  not a registered job. Neither path signs, installs or starts the job.

Development mode is a separate compile choice for both peer objects and
a sealed policy in both images, not a retry after a failed check. It
requires a release-signed deployment manifest with explicit mac_validation,
original non-root uid, exact file digests, designated requirements and
CDHashes. Local signatures must be valid ad hoc with role identifiers
`org.workbench.first.host` and `org.workbench.first.owner`. Peers check
the kernel audit token, uid, role and pinned CDHash. No change to SDK
signature checks, other scopes or Android signer requirements.

## Baseline and rollback

Absent a verified common admission fence for every Appium and ADB forwarding
owner, do not collect or release. The retained Workbench flock only excludes
Workbench. Session discovery on one server and an ADB forward listing do not
freeze other issuers. The existing attended reader does not authorize the
four-UID request. The review sampler binds each actual round to its original
state, owner sets, deployment, selection, epoch and cutoff, then independently
reopens the audit inside and after the owner scope. It never promotes those
bytes to a lease commit. Historical terminal stays unknown. Withhold unapproved
material and builds on cancellation; do not touch shared state or reset the lease.
