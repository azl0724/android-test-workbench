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

## Remaining before activation

The exchange still returns a dormant reservation. It does not provide the
authenticated Android carrier, launch or final observation source. The
carrier must provide the scoped activation_stream and close_observer
operations, keep withdrawal live, drain wait output without losing evidence
and deliver the complete original records. An independently approved first
Binder transfer and current deployment-generation decision are not enabled.
The final runtime mapping of custom package identities and distinct terminal
facts for the registered instrumentation and actual server process remains
open. The existing helper verifier still enforces the stock contract.
No background stop by package name is authorized.

The detached build compiles the new Java producer and observer, and verifies
the overlay hashes. It is not a full upstream Gradle build or a device test.
The finite pool and the short fixture path do not prove the complete live
allocation or the default 900-second task. Do not shorten or renew it.
