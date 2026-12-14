# Isolated four-package read (not deployment)

Build on the original Mac with Python 3.12 `-I -S scripts/build_station_host.py
--helper-review` followed by the prior private review directory, independently
recorded SHA-256 of its canonical review.json, and a fresh private destination.
This checks the prior reviewed host and copies only the eight named input
files. No current registration, signing operation, APK transfer or launch.
The digest pins comparison data, not authorization. Keep this diagnostic
image, inputs and evidence private. Its hash is distinct from the session host.

* `--check-helper-read` checks the inputs and briefly takes the existing
  recovery lock. No transport selection, approval, outbound request or lease
  transition. It does not reserve a future lock or attest a live device.
* Only after review, the original operator runs that image with
  `--attended-helper-installation` in the foreground. Check the displayed
  original target. One fresh macOS device-owner authentication covers one
  fixed read on the retained transport. The 25 seconds include input checks,
  selection, authentication, observation and publication, not 25 seconds
  after approval. There is no background continuation.
* The operator lease directory holds an exclusive intent per review digest.
  An interrupted attempt with only an intent remains unknown. Neither a
  candidate nor a failure file alone is affirmative evidence. Retain the
  **same invocation's** pending terminal JSON and actual process exit.
  Only exit **20** after the in-lock write and final guard, together with
  a complete line whose candidate_sha256 matches the private candidate,
  confirms an observation. Read the comparisons from those private bytes.
  Never use a pipeline's last exit as the reader's status. Exit 2, missing
  exit, short/late output or any mismatch means unconfirmed even if a
  pending line was visible. Do not retry, replace files or clear quarantine.
  Exit 0 is reserved for offline checks; no live exit authorizes recovery.

For user 0, normal and retained-package listings and path results must agree
before and after the read. Only one conventional base APK is supported.
The installed digest is measured on the device. It maps to a certificate
only through exact reviewed bytes or the same role's pinned stock build;
Settings retains its own pin. A different known signer means incompatible
with the exact-signer contract, not a verdict about platform signing lineage.
A different unknown build, split install, retained data, conflicting UID or
unreadable path stays unverified. Absence means no installation observed
for user 0, never global absence. A package result does not establish
session ownership, exclusive UID ownership, cleanup or installation consent.
No output authorizes replacement, uninstall, reset or a Workbench session.
