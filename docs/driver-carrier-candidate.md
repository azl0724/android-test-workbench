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

## Mac lifecycle and limits

After the two inventory replies the selected Runner stream is prepared
before op 5. Its reply means discovery registration, not startup. The single
launch commits under the original send guard. The original shell-v2 reader
checks the launch-bound HTTP bind status before POST; it keeps draining
through the DELETE status, final instrumentation result, shell exit and EOF.
The Observer separately correlates the original instance and session (op 6),
accepts WBD1 only inside op 7, and returns seven original lifetime marks in
op 8. Do not translate either source into a package stop or an idle sample.

The cleanup capability keeps the original lease, selected transport,
daemon and stream identities. Only an already correlated session can spend
the reserved inner DELETE after withdrawal. Both paths share its one write
slot. A lost response does not trigger another DELETE. Only a matching
complete inner 200/null permits notification of the Runner. Op 9 is an
authenticated phase- and transcript-specific unbind receipt; at an inventory
boundary it does not require launching a Runner. A missing receipt, watcher
or terminal remains unresolved. Owner STOP/DONE fences business sends only.

## Host boundary

For an independently approved observed_home task the narrow discovery run
uses route B, --max-actions 1 --max-depth 1 --max-pages 2 --repeats 1
--html-report. For home only use --max-actions 0. The CLI default of 40
is outside this mode. Supply the actual matching private device profile and
task, never guest-read data. A short 60 s trial must be explicit in the
approved task and fit the remaining Owner budget. No silent reduction of
the 900 s default. A retest requires the original report, unique business
issue ID and hash-matched rule with a single expect step. A navigation
suggestion is not an issue. The scoped result is a flat package element
projection, not hierarchical XML or pixels. A click and a Back each need
their own receipt and subsequent observation.

## Role evidence and remaining gates

The raw reservation is eligible only after the signed exchange has attached
the original boot monitor, the release and image generation are current and
the same reservation has actually been delivered. This check is not an
activation grant. The APK and signer measurements remain mandatory.

The fixed shell-v2 preflight on the selected transport checks user 0,
registration, advertised --no-test-api-access support and explicit AMS UID
state for each role. Before Observer launch this includes the Observer.
The existing pre-launch and post-exit samples now also require the *same*
two distinct, singly assigned application UIDs to read 20 (NONEXISTENT).
The original pidof check remains a veto only. No force-stop or generic
command route. Unsupported output, an occupied UID or any ambiguity stops
the attempt. Check the target OS's actual output, permission and flag
semantics separately before deployment. The bounded queue is 39: five setup,
five activation (including the new baseline), 27 session, two cleanup.

The test instrumentation runs in the server target. instrumentation_finished
requires the retained nonce-correlated -w result; server_exited requires
the corresponding authenticated seven marks including death. Neither
alone suffices: both require the verified DELETE sequence and matching final
per-role UID observations. No second process death is invented. A sample
is point-in-time evidence, not continuous protection against unrelated
processes restarting. The two legacy stop_owned records remain readable
but are not mixed with the scoped pair. After a business stop the permit
may still fetch the same final idle evidence; this does not reopen business,
publish a successful terminal, or waive quarantine. Local detach alone is
not release: the acknowledged cancellation for the exact reservation must
also finish under the original deadline.

Host tests use temporary leases, synthetic shell replies, local socketpairs
and isolated approval doubles. They do not verify the actual OS, deployment
or handset. Private release inputs, issuer, fresh boot approval, scoped
profile/task and separate deployment review are still required. No outbound
policy has been enabled.
