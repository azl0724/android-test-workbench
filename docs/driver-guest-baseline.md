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
