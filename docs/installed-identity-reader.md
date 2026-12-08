# Installed launcher identity: read scope, not session admission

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

Production integration requires (1) an independent existing dispatcher
mapping the handoff to the resource and granting this exact identity operation,
(2) a service owner which binds the existing transport generation and
serializes revocation with dispatch, and (3) a permitted reader for the
foreground Android user. The existing recipient signature format covers
package presence only. No CLI trust root, input schema, wire command,
permissions, quarantine flags or session rules are changed here. These
components are intentionally not wired to a live device pending those inputs.
