# First foreground observation: explicit operator build

This build trusts the original Mac operator and the normal local OS. It
does not trust a new serial, a policy supplied in a task, or another machine.
It is a software test mode, not a fallback on failure of a release build.
No existing quarantine is cleared by building, registering or confirming it.

* Build with `python3.12 -I -S scripts/build_station_host.py --first-observation DEST`
  into a fresh private directory. This adds the scoped native issuer only
  to that Host. Do not use a linked exchange or a standalone Owner with it.
* For the private unsigned Observer build use the existing
  `scripts.build_observer_apk` module with `--first-issuer PUBLIC_PEM REVIEWED_SHA256`.
  This is an APK input pin, not deployment approval. The matching public point
  must be the one in the original project software issuer. The corresponding
  private key stays local, at the existing operator-directory layout next to
  the executable (`local-first-keys/issuer`); only the native issuer opens it.
  There is no path/key argument in run. No keys are created by these steps.
* For offline first-only preparation use a new private directory with
  `python3.12 -I -S scripts/stage_operator_build.py prepare-first CONFIG JOURNAL RECEIPT DIR`,
  then the same program with `candidate-first CONFIG JOURNAL RECEIPT DIR RUNTIME_JSON`.
  The private runtime JSON contains only the five absolute paths runtime,
  candidate, node, sdk and java. This alternative to interactive field entry
  pins the verified runtime and lets the OS choose one loopback port. The
  port is released immediately after pairing and must be checked again under
  the real lease. This neither approves a site nor confirms a session.
* Only after exact review and actual authorized signing: private
  `DEST/first-session` holds CONFIG, JOURNAL and RECEIPT from the original
  confirmed resource read, the paired PROFILE and TASK from bind-first or candidate-first,
  issuer.pem and installed-set.json. The latter is a JSON array of positive
  deployment epoch and four ordered [package, final APK SHA256, certificate
  SHA256] rows: server, server.test, Settings and Observer. Use the actual
  approved final artifacts, never unsigned hashes or a guessed signer.
  Settings is independently pinned. The other three share the approved signer.
* `python3.12 -I -S scripts/prepare_first_site.py DEST` writes review.json
  exclusively. The operator compares the host digest, original resource,
  first-only intent, issuer and final measured Android rows against the
  reviewed deployment before designating those exact bytes current.json.
  The public binding check is `workbench-host --check-first-site`; it does
  not test the key, grant, actual connected device or current install.
  Retiring the record invalidates the scope. Keep spent claims and receipts.
* Use the ordinary run entry with that exact package, profile, task, one
  repeat, one page, zero depth/actions and HTML enabled. No rules or retest.
  Console review and attended confirmation precede signing. A new attempt
  requires a fresh confirmation. Workbench holds the original DeviceLease,
  reserves the system port without listening and checks the original local
  server's host forward table, never removing a forward. Unknown occupancy
  stops admission. This is cooperative, not distributed mutual exclusion.
* A single issuer signs the Android redemption acknowledgement and the
  one-use WBLA1 transcript; the reservation nonce is not a signature.
  The fixed pre-launch baseline also hashes the Observer base APK. The
  original sealed daemon, two inventory reads, session witnesses, DELETE,
  per-instance exit checks and private durable disposition remain required.
  A successful build or synthetic session is not device acceptance.
