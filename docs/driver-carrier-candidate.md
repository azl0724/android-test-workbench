# Observer duplex candidate — review boundary

This is source for a partial transport, **not** an enabled deployment. No
listener is started by a build, Application.onCreate, or the host preflight.
The test-only self-targeted BootstrapInstrumentation requires a separate
approved image. The bound service stays non-exported. Do not enable outbound
traffic, change runtime pins or treat a public APK as enrolled.

* The retained WBC2 connection has one monitor per side. An independently
  approved fresh boot must now cover workbench.owner-boot/2+WBLA1. On the
  redeemed connection only, WBA3 requests one binding of the 201-byte Mac
  offer and 97-byte Observer answer. WBAP carries a fixed WBLA1 record and
  bounded detached signature; no generic signing operation. The intent hash
  commits to the original attempt and lease. The boot digest includes a new
  nonce. The Owner checks enrollment, the original lease and deployment,
  and caps remaining time to the earlier of the task and Owner drain boundary.
  STOP/DONE belongs to this sender, not the Android terminal.
* The selected shell-v2 worker owns the single status stream. Only the Mac
  public offer is included in bootstrap arguments; sendStatus returns the
  Observer challenge and point. This relies on the exact approved component,
  selected transport and watcher; neither a name nor a UID authenticates
  an app. A second selected stream with the same transport ID addresses the
  localabstract listener directly. P-256 ECDH, HKDF-SHA256, direction-separated
  HMAC-SHA256 and sequential WBC3 frames provide possession and integrity,
  **not confidentiality**. No forwarding, reconnect, log or durable channel key.
* The Observer accepts no business request on possession alone. It checks
  WBLA1 against the separately sealed issuer and the new channel transcript,
  then checks the separate WBR1 redemption via openInventory. Its clock starts
  before generating the challenge. The initial 30 s and inventory 15 s windows
  do not extend the signed run deadline. The current 90 s Owner still does
  not support the default 900 s task.
* Ops 0–4 are proof, scoped approval, inventory preparation and two WBO1
  reads. Android ops 5–9 perform discovery, createdReply, receivedDelete,
  finishReceipt and finish. A lost watcher, stream or response is not success.
  Failed cleanup remains unconfirmed. A valid DELETE record alone is not exit.

## Not connected

The private exchange link, approved boot and release images, signed deployment
and issuer asset are separate requirements. Even with those inputs the raw
reservation still lacks the independent helper lifecycle required by
IssuedTicket.require_observers. In particular, PeerBridge._PAIR is only a
veto: neither package-name absence nor Binder death proves both individual
preflight and owned stop/idle transitions. No readiness is granted. The Mac
inventory port is built but the production wrapper must not enter it yet.
Connecting the real registered instrumentation and server observations, runner
launch and drain, and the authenticated Mac legs of ops 5–9 (including a
separate bounded close receipt on early failure) remains necessary. Never send
the older bare WBD1 on WBC3. No on-device execution or live issuer was tested.
