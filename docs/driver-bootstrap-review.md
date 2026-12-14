# Scoped bootstrap and controlled listener — review boundary

This increment does **not** authorize activation. The stock daemon sandbox
still denies outbound traffic. No listener, launch job, signer, Android
permission, broadcast receiver, or policy entry is added.

* The foreground owner has a single initial-transfer slot on the private
  queue. Selection uses a different socket and write permit. Only a canonical
  numeric endpoint matching the leased resource is eligible. An exact
  length-prefixed response and EOF are necessary, not identity evidence.
  The one-request property is not a guarantee about stock TCP reconnects.
* The issued ticket retains the original selection and checks it at each
  protected write. The local MacBootstrapTicket is a send capability, not
  a replacement for station readiness. For a redeemed attempt, the authenticated
  owner must retain the original Observer stream and the original runner
  shell-v2 wait stream. No replacement endpoint, stream, or grant is accepted.
  The two inventories still precede PeerBridge. No peer receipt is inferred
  from the selection, a successful process launch or a local write.
* The detached server overlay binds HTTP on loopback only. No MJPEG is
  launched. ENTERED publication requires an active channel and is still
  subject to the observer's admission. The inner DELETE reply precedes a
  single WBD1 receipt (second challenge, generation digest and exact session).
  Only the original observer binding can acknowledge it to the runner.
  WBA2 commits the frame digest, not a clean verdict. Neither framing nor a
  nonce authenticates the carrier. Runner completion additionally needs the
  original wait stream, independent instance exit and correlated helper facts.
  Failure before POST may still require separate Observer cleanup.
* Observer packaging now consumes a build-only detached approval:
  release.pem, issuer.pem, resource.sha256, grant and observer-scope.sig.
  The signed canonical preimage is defined in scripts/observer_issuer.py.
  It is distinct from the launch approval and contains no future image hash.
  The offline command below compares an external signed deployment inventory
  against the independent policy, existing package roles, executable identities
  and pinned tools. It does not install, consume or advance an approved epoch.
  Stock runtime pins remain unchanged. No custom hash becomes a device pin by
  passing this comparison.

Run only with the approved private inputs, never add them to the checkout:

    python3.12 -m scripts.verify_deployment_inputs PRIVATE_DIRECTORY SDK JAVA_HOME

The verifier expects deployment.json and deployment.sig plus the two final
Mac images and server.apk, server-test.apk, settings.apk and observer.apk.
Only the offline digest is returned. An empty enrollment stops before file reads.

## Build and activation are different decisions

The frozen client record is (uid, resource, grant, issuer public key); the
peer record is (listener path, uid). The owner record is (release public
key, key tag, command, intent digest, maximum duration). Build both images
from these reviewed constants, not each other's future hashes. Then measure
the final approved images. Both processes require the **same** canonical
workbench.deployment-inputs/2 document and detached signature beside
both executables. The v2 preimage in deployment_identity.verified adds a
positive epoch. It binds both signed images, listener, ledger, key reference
digest, issuer, Android identities and task scope. Existing Host launcher
approval remains independently required. Peer verification still uses the
kernel token and the opposite image's exact CDHash. The stock Mac runtime
hashes are not the custom pair's installed hashes. Both independent inventory
reads and the fixed selected-transport measurement must match the latter
and the original Settings build.

Every Owner starts inactive. Only a new approval by the independent release
role over the exact boot request bytes can activate it. The private journal
directory carries boot-<digest>.request and its sibling .sig, never an active
bit. Removing or replacing the approval invalidates the attempt. The approval
must fit inside the original process horizon including cleanup. No signer is
implemented here. A signed manifest alone does not approve a new boot.

WBC2 commits the manifest digest. Only the one original authenticated
redemption stream registers the sender. Its close request binds the boot,
intent and a fresh close challenge. The Host drains the same ServiceGeneration
as the business sends before replying; EOF, timeout and missing replies never
certify shutdown. Cancellation before delegation can cancel a reservation
but supplies no sender-exit receipt. The pre-POST observer retirement callback
is captured on the original activation pull; it cannot authorize business
or certify lease release. Original runner wait output is drained independently
and is never alone a process-death receipt.

## Remaining before activation

The exchange still yields a dormant reservation: no authenticated Android
bootstrap carrier, launch or terminal producer is established. The observer
manifest has no BootstrapInstrumentation. The host-side stream consumer
does not implement the Android producer. Instance-bound cleanup across all
DELETE and terminal paths after business revocation remains open. The
offline outbound policy rendering is not an active sandbox rule or a test
of daemon reconnect behavior.
No background stop by package name is authorized.

Unsigned build checks are not a device test.
The finite pool and the short fixture path do not prove the complete live
allocation or the default 900-second task. Do not shorten or renew it.
