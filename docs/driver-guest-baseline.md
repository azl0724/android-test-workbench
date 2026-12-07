# Lease-bound guest baseline (read only; not session admission)

The internal `owned_session(..., guest_transport=broker)` branch acquires a
real DeviceLease, then calls `broker.claim(lease)`. The trusted coordinator
must return the authorized serial, current lease key, positive numeric ADB
transport ID and a deadline-aware factory for fresh connected sockets to the
**same authenticated, already running server instance**. A server restart must
invalidate that factory. Serial/transport IDs alone do not authenticate a peer.
There is no profile/CLI option for supplying a socket, command or broker.

The reader uses the [AOSP transport-ID selection protocol](https://android.googlesource.com/platform/system/core/+/6ce44041b58fc588f9906e550082b85f1097a981/adb/client/adb_client.cpp)
and raw shell-v2 stdout/stderr/exit frames. The only queries are the registered
runner for the fixed Server target and individual pidof queries for the three
fixed packages. No whole-device inventory, PID persistence, mutation or retry.
No PID reported is a point observation, not proof of idleness; any pre-existing
PID is unattributed. Permission, transport or malformed-response failures leave
the lease quarantined. Neither an empty listing of processes nor package
identity verification can promote this read-only branch into a session.

The original operator separately reported the expected runner, no Server/Test
PID reported and pre-existing Settings of unknown ownership. Those facts belong
to a returned lease. They are not executable input. A help-command exit 255
without an exit-info listing is not a permission diagnosis or an exit receipt.

Run `python -m unittest discover -s tests -p test_guest_baseline.py -v`.
Tests use real locks and local socket pairs with synthetic guest replies. The
production coordinator socket factory, guest launch-generation identity and
independent termination tied to that session's DELETE remain outstanding.
Do not start a helper to test this reader, infer guest exit from a host child,
or return a trusted terminal receipt from baseline data.

## Explicit Mac CLI read-only preflight

`python -m workbench run --package PACKAGE --device-profile PROFILE --task-config TASK --guest-read-preflight --output OUT`
or `python -m workbench retest --report REPORT --issue ISSUE --device-profile PROFILE --task-config TASK --guest-read-preflight --output OUT`
(supply matching rules for an assertion retest). No serial or server address
override. The private bound profile selects the device; the OS, not the
profile, identifies the accepted TCP peer. Each connection must belong to
the same user, same executable vnode as the pinned SDK adb and same process;
a kernel watch invalidates the scope on exit or exec. Only IPv4 loopback 5037
is contacted, under the lease, with no discovery, server autostart or restart.
The serial-specific ADB selection returns the transport ID used for all reads.
Read success publishes classifications only, returns the read-only lease and
exits 2 (no UI test). Communication or identity loss after locking quarantines.
This is distinct from session admission. Linux CI skips the macOS kernel-peer
test; the synthetic Mac test uses isolated ports and a test executable pin.

## Original operator: generate the narrow configuration instead of a UI profile

First use the original operator's adjudicated one-line serial selection (private
regular file owned by that operator, no links, mode 0600), pinned SDK location
and an existing operator-only output directory. Do not pass a credential,
device ledger or raw device report. This offline initializer does not enumerate
devices, select a default, create an authorization or contact a server:

    python -m workbench init-guest-read --serial-file "$PRIVATE_SELECTION" --sdk "$SDK" --output "$PRIVATE_DIR/read.json"
    python -m workbench run --package com.pengyou.cloneapp --guest-read-preflight --guest-read-config "$PRIVATE_DIR/read.json" --output "$OUT"
    python -m workbench retest --report "$REPORT" --issue "$ISSUE" --guest-read-preflight --guest-read-config "$PRIVATE_DIR/read.json" --output "$OUT"

For a business-assertion retest supply its original matching rules as usual.
The generated file (0600, no overwrite) binds only this package, task, read
operation and CTO decision. The SDK digest is independently pinned in code.
No home anchor, agreement, component-ownership claim or session permission is
generated. The operator, not the file format, is responsible for issuing the
selection from the authorized resource record. In preflight the pinned server
must select the serial and independently return that same serial by transport
ID before any guest query. This is a transport binding, not device attestation
or evidence of exclusive ownership. Unknown/mismatched binding stops and
quarantines the lease. A successful preflight still ends with exit 2 and zero
UI actions. Session execution does not accept this read-only configuration.
