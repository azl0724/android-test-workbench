"""Coordinator-owned final send boundary for the offline fixture transport."""
import json
import hashlib
import os
import select
import subprocess
import sys
import threading
import time


class Halt(Exception):
    pass


class FixtureTransport:
    def __init__(self, fixture, journal, seconds, operations, faults=None, clock=time.monotonic):
        self.journal, self.clock = journal, clock
        self.deadline = clock() + seconds
        self.limit, self.used, self.revoked = operations, 0, False
        self.faults = faults or {}
        self.quarantined = False
        self.send_lock = threading.Lock()
        self.timer = None
        self.revoked_at = None
        self.decisions = {}
        self.inflight = {}
        self.cleanup_expired = threading.Event()
        self.cleanup_deadline = None
        self.cleanup_watchdog_at = None
        self.arm_deadline()
        self.process = subprocess.Popen(
            [sys.executable, "-m", "workbench.ui_fixture_worker", str(fixture),
             str(journal.directory / "fixture-receipts.jsonl")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            bufsize=0)
        for stream in (self.process.stdin, self.process.stdout):
            os.set_blocking(stream.fileno(), False)
        self.buffer = b""

    def arm_deadline(self):
        if self.timer is not None:
            self.timer.cancel()
        self.timer = threading.Timer(max(0, self.deadline - self.clock()), self.expire)
        self.timer.daemon = True
        self.timer.start()

    def expire(self):
        # No file I/O here: durable-intent fsync cannot hold the cutoff thread.
        with self.send_lock:
            if self.clock() >= self.deadline:
                self.revoked = True
                self.revoked_at = self.clock()
                for key, cleanup in self.inflight.items():
                    if not cleanup and self.decisions.get(key) == "pending":
                        self.decisions[key] = "execution_unknown"

    def now(self):
        return self.clock()

    def check_business(self):
        if self.revoked or self.now() >= self.deadline:
            self.revoked = True
            raise Halt("time_limit")

    def unknown(self, key):
        with self.send_lock:
            if self.decisions.get(key) != "completed":
                self.decisions[key] = "execution_unknown"
            self.quarantined = True

    def cleanup_watchdog(self):
        # This callback never calls Journal. Storage may remain blocked forever.
        with self.send_lock:
            self.cleanup_expired.set()
            self.cleanup_watchdog_at = self.clock()
            self.quarantined = True
            for key, cleanup in self.inflight.items():
                if cleanup and self.decisions.get(key) == "pending":
                    self.decisions[key] = "execution_unknown"
        try:
            if self.process.poll() is None:
                self.process.kill()
        except OSError:
            pass

    def request(self, op, category="observation", cleanup=False, semantic_context=None, **payload):
        if self.quarantined and not cleanup:
            raise Halt("device_quarantined")
        end = (self.cleanup_deadline if self.cleanup_deadline is not None else self.clock() + 0.25) if cleanup else self.deadline
        if not cleanup and (self.revoked or self.now() >= self.deadline or self.used >= self.limit):
            self.revoked = True
            raise Halt("time_limit" if self.now() >= self.deadline else "operation_limit")
        self.used += 1
        key = str(self.used)
        request = dict(op=op, dispatch_id=key, **payload)
        wire = (json.dumps(request, separators=(",", ":")) + "\n").encode()
        fd = self.process.stdin.fileno()
        if len(wire) > os.fpathconf(fd, "PC_PIPE_BUF"):
            raise Halt("oversize_dispatch")
        crossing = self.used == self.faults.get("cross_deadline_request") and not cleanup
        if crossing:
            self.deadline = min(self.deadline, self.clock() + 0.002)
            self.arm_deadline()
        semantic = hashlib.sha256(json.dumps([op, semantic_context, payload], sort_keys=True).encode()).hexdigest()
        intent_started = self.clock()
        self.journal.append("intent", dispatch_id=key, semantic_step_id=semantic, operation=op,
                            source=semantic_context, action=payload,
                            category=category, reserved=1, deadline=end if cleanup else self.deadline,
                            precheck_at=self.clock(), sync_delay=0.012 if crossing else 0)
        durable_seconds = self.clock() - intent_started
        queue_started = self.clock()
        if self.used == self.faults.get("queue_cross_request") and not cleanup:
            self.deadline = min(self.deadline, self.clock() + 0.002)
            self.arm_deadline()
            time.sleep(0.012)  # queued work resumes only after absolute cutoff
        queue_seconds = self.clock() - queue_started
        remaining = max(0, end - self.clock())
        if not cleanup:
            remaining = max(0, self.deadline - self.now())
        wait_started = self.clock()
        ready = select.select([], [fd], [], remaining)[1]
        wait_seconds = self.clock() - wait_started
        # Acquire before the FINAL check. Never do disk I/O or wait while locked.
        not_sent = False
        try:
            with self.send_lock:
                if not ready or self.clock() >= end or (cleanup and self.cleanup_expired.is_set()) or (not cleanup and (self.revoked or self.now() >= self.deadline)):
                    self.revoked = True
                    not_sent = True
                else:
                    written = os.write(fd, wire)  # nonblocking atomic PIPE_BUF-sized write
                    self.inflight[key] = cleanup
                    self.decisions[key] = "pending" if written == len(wire) else "execution_unknown"
        except BlockingIOError:
            not_sent = True  # atomic nonblocking write accepted zero bytes
        except OSError:
            self.quarantined = True
            raise Halt("execution_unknown")
        if not_sent:
            self.journal.append("terminal", dispatch_id=key, status="not_sent_deadline",
                                final_check_at=self.clock(), deadline=end if cleanup else self.deadline,
                                revoked_at=self.revoked_at, transport_sent=False,
                                durable_seconds=durable_seconds, queue_seconds=queue_seconds,
                                wait_seconds=wait_seconds)
            raise Halt("time_limit")
        if written != len(wire):
            self.quarantined = True
            raise Halt("execution_unknown")
        while True:
            timeout = max(0, end - self.clock()) if cleanup else max(0, self.deadline - self.now())
            if b"\n" not in self.buffer:
                wait_started = self.clock()
                ready = select.select([self.process.stdout], [], [], timeout)[0]
                wait_seconds += self.clock() - wait_started
                if not ready:
                    self.revoked = self.quarantined = True
                    self.unknown(key)
                    raise Halt("execution_unknown")
                chunk = os.read(self.process.stdout.fileno(), 65536)
                if not chunk:
                    self.quarantined = True
                    raise Halt("worker_exited")
                self.buffer += chunk
            if b"\n" in self.buffer:
                row, self.buffer = self.buffer.split(b"\n", 1)
                envelope = json.loads(row)
                if envelope.get("dispatch_id") != key:
                    # A late response must never confirm a different dispatch/cleanup.
                    self.journal.append("late_receipt", dispatch_id=str(envelope.get("dispatch_id")),
                                        reason="different_dispatch", observed_at=self.clock())
                    continue
                result = envelope["result"]
                if cleanup and result != {"closed": True}:
                    self.quarantined = True
                    raise Halt("cleanup_unconfirmed")
                # The receipt and cutoff compete at the same boundary. A sealed
                # unknown never becomes completed, even when bytes later arrive.
                with self.send_lock:
                    decision_at = self.clock()
                    if self.decisions.get(key) == "pending":
                        if (decision_at >= end or cleanup and self.cleanup_expired.is_set() or
                                not cleanup and (self.revoked or decision_at >= self.deadline)):
                            self.decisions[key] = "execution_unknown"
                        else:
                            self.decisions[key] = "completed"
                    decision = self.decisions.get(key, "execution_unknown")
                    if decision != "completed":
                        self.quarantined = True
                observation = ({k: result[k] for k in ("allowed", "page", "viewport", "controls",
                                                      "views", "same_page_scroll", "anchors") if k in result}
                               if result.get("allowed") else {"allowed": False})
                self.journal.append("terminal", dispatch_id=key, status=decision,
                                    decided_at=decision_at, observation=observation,
                                    receipt=envelope.get("receipt", {}),
                                    durable_seconds=durable_seconds, queue_seconds=queue_seconds,
                                    wait_seconds=wait_seconds)
                if decision != "completed":
                    self.journal.append("late_receipt", dispatch_id=key, reason="after_cutoff",
                                        observed_at=decision_at)
                    raise Halt("execution_unknown")
                # A timely sealed observation remains available for archival even
                # when durable terminal persistence crosses the business cutoff.
                # Every subsequent dispatch still checks the absolute deadline.
                self.last_completed_dispatch = key
                return result

    def close(self):
        self.cleanup_deadline = self.clock() + 0.25
        watchdog = threading.Timer(0.25, self.cleanup_watchdog)
        watchdog.daemon = True
        watchdog.start()
        try:
            self.request("close", category="cleanup", cleanup=True)
        except (Halt, OSError, ValueError):
            self.quarantined = True
        finally:
            self.timer.cancel()
            self.process.kill() if self.process.poll() is None else None
            self.process.wait(timeout=1)
            watchdog.cancel()
            self.process.stdin.close()
            self.process.stdout.close()
            self.journal.append("health", status="quarantined" if self.quarantined else "finished",
                                cleanup_deadline=self.cleanup_deadline, watchdog_at=self.cleanup_watchdog_at,
                                worker_exit=self.process.returncode)
