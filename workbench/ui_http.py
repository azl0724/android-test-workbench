"""Single-request loopback HTTP transport with an explicit final send boundary.

This primitive grants no device/session permission. Its caller must own and
admit the server, scope, command and lifecycle. No retry, proxy or redirect.
"""
import hashlib
from contextlib import nullcontext
import http.client
import json
import math
import re
import secrets
import socket
import threading
import time
from urllib.parse import urlsplit
from .station_deployment import CLEANUP_SECONDS

from .driver_errors import Halt
from .ui_http_evidence import command_evidence, response_evidence


def _body(response, limit=8*1024*1024):
    if not response.chunked:
        return response.read(limit+1)
    # HTTPResponse tolerates EOF while discarding trailers. The owned JSON
    # peer uses plain chunks only; require each CRLF, including the last.
    stream=response.fp
    data=bytearray()
    for _ in range(65536):
        line=stream.readline(19)
        if not re.fullmatch(rb'[0-9a-fA-F]{1,16}\r\n',line):
            raise Halt('invalid_http_framing')
        size=int(line,16)
        if size>limit-len(data):
            raise Halt('response_too_large')
        block=stream.read(size+2)
        if len(block)!=size+2 or not block.endswith(b'\r\n'):
            raise Halt('incomplete_http_response')
        if size==0:
            return bytes(data)
        data.extend(block[:-2])
    raise Halt('invalid_http_framing')


class DeadlineHTTP:
    def __init__(self, url, journal, seconds, operations, *, lifecycle_end=None):
        target = urlsplit(url)
        if (target.scheme != "http" or target.hostname != "127.0.0.1" or not target.port or
                target.username or target.password or target.query or target.fragment or
                any(ord(c) <= 32 for c in target.path)):
            raise ValueError("owned loopback endpoint required")
        if not 0 < seconds <= 86400 or type(operations) is not int or not 1 <= operations <= 10000:
            raise ValueError("transport budget")
        self.host, self.port, self.prefix = target.hostname, target.port, target.path.rstrip("/")
        self.journal, self.limit, self.used = journal, operations, 0
        now = time.monotonic()
        self.deadline = now + seconds
        self.lifecycle_end = lifecycle_end
        if lifecycle_end is not None:
            if not math.isfinite(lifecycle_end) or not now+CLEANUP_SECONDS < lifecycle_end <= self.deadline:
                raise ValueError('driver_owner_cleanup_window')
            self.deadline = lifecycle_end - CLEANUP_SECONDS
        self.lock = threading.Lock()
        self.serial = threading.Lock()
        self.socket = None
        self.active = None
        self.decisions = {}
        # Monotone conservative evidence: set BEFORE attempting a socket send.
        # False proves no request bytes could have left this transport, even if
        # intent persistence/queueing failed or the deadline expired first.
        self.may_have_sent = False
        self.revoked = self.quarantined = False
        self.cleanup_deadline = None
        self.cleanup_exchange = None
        self.cleanup_limit = None
        self.delete_accepted = False
        self.creation_nonce = None
        self.resource_guard = None
        self.first_scope = None
        self.accepted_peer = None
        self.peer_bridge = None
        self._focus_reader = None
        self.closed = False
        self.timer = self.arm(self.deadline, False)
        self.cleanup_timer = None

    def arm(self, deadline, cleanup):
        timer = threading.Timer(max(0, deadline - time.monotonic()), self.expire, args=(cleanup,))
        timer.daemon = True
        timer.start()
        return timer

    def expire(self, cleanup=False):
        with self.lock:
            if not cleanup:
                self.revoked = True
            elif self.cleanup_deadline is not None and time.monotonic() >= self.cleanup_deadline:
                self.quarantined = True
            connection = None
            if self.active and self.active[1] == cleanup:
                key = self.active[0]
                if self.decisions.get(key) == "pending":
                    self.decisions[key] = "execution_unknown"
                    self.quarantined = True
                connection = self.socket
        # No journal I/O and no waiting for a writer; interrupt a hung read.
        if connection is not None:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def begin_cleanup(self):
        # Repeated calls never extend the original cleanup window.
        if self.cleanup_deadline is None:
            self.expire()
            self.cleanup_deadline = time.monotonic() + CLEANUP_SECONDS
            if self.lifecycle_end is not None:
                self.cleanup_deadline = min(self.cleanup_deadline, self.lifecycle_end)
            self.cleanup_timer = self.arm(self.cleanup_deadline, True)

    def check_business(self):
        if self.revoked or time.monotonic() >= self.deadline:
            raise Halt("time_limit")
        if self.quarantined:
            raise Halt("device_quarantined")

    def request(self, method, route, body=None, *, category="observation", cleanup=False, delivery=None,
                adjacent=None):
        if self.closed:
            raise Halt("transport_closed")
        if method not in {"GET", "POST", "DELETE"} or not route.startswith("/") or \
                any(ord(c) <= 32 or ord(c) >= 127 for c in route) or "#" in route:
            raise ValueError("invalid HTTP command")
        if cleanup and (method != "DELETE" or not route.startswith("/session/") or route.count("/") != 2):
            raise ValueError("cleanup permits session deletion only")
        if category not in {"user_action", "observation", "framework_revisit", "recovery", "cleanup"}:
            raise ValueError("invalid category")
        if cleanup != (category == "cleanup"):
            raise ValueError("cleanup category mismatch")
        payload = b"" if body is None else json.dumps(body, allow_nan=False, separators=(",", ":")).encode()
        path = self.prefix + route
        creating = method == "POST" and route == "/session" and self.resource_guard is not None
        bridge = self.peer_bridge if creating or cleanup else None
        scoped = self.peer_bridge is not None and bridge is None
        if delivery is not None and (type(delivery) is not dict or delivery or not scoped
                                     or category not in ('user_action','recovery')):
            raise ValueError('invalid navigation evidence sink')
        if delivery is not None:delivery['downstream_write']='not_sent'
        nonce = secrets.token_hex(16) if cleanup or creating or scoped else None
        correlation = f"X-Workbench-Cleanup: {nonce}\r\n" if cleanup else ""
        if creating:
            correlation = f"X-Workbench-Create: {nonce}\r\n"
        if scoped:
            header='Observe' if category=='observation' else 'Navigate'
            correlation = f"X-Workbench-{header}: {nonce}\r\n"
        wire = (f"{method} {path} HTTP/1.1\r\nHost: {self.host}:{self.port}\r\n{correlation}"
                f"Content-Type: application/json\r\nContent-Length: {len(payload)}\r\n"
                "Connection: close\r\n\r\n").encode() + payload
        if len(wire) > 65536:
            raise ValueError("request too large")
        # One socket/decision at a time. Waiting here does not pre-authorize send.
        with self.serial:
            # No previous page or package value is substituted. The focus
            # immediately after selection must still be the last wire event.
            previous_reader, self._focus_reader = self._focus_reader, None
            if adjacent is not None and not (
                    scoped and category == 'observation' and self.resource_guard is not None
                    and previous_reader is not None
                    and adjacent == self.last_completed_dispatch == f'http-{self.used}'
                    and self.decisions.get(adjacent) == 'completed'):
                raise Halt('driver_selection_boundary')
            if creating:
                self.creation_nonce = None
            if self.closed:
                raise Halt("transport_closed")
            if self.first_scope is not None:
                self.first_scope.authorize(self, method, route, payload, category, cleanup)
            if cleanup:
                self.cleanup_exchange = None
                self.cleanup_limit = None
                self.delete_accepted = False
                self.begin_cleanup()
            else:
                self.check_business()
                if self.used >= self.limit:
                    raise Halt("operation_limit")
            end = self.cleanup_deadline if cleanup else self.deadline
            self.used += 1
            key = "http-" + str(self.used)
            if delivery is not None:delivery['dispatch_id']=key
            command = command_evidence(method, route, body)
            self.journal.append("intent", dispatch_id=key, operation="http", category=category,
                                command=command,
                                reserved=1, deadline=end,
                                semantic_step_id=hashlib.sha256(wire).hexdigest(),
                                action={"method": method, "route_sha256": hashlib.sha256(route.encode()).hexdigest()})
            connection = None
            response = None
            binding_timer = None
            status = "execution_unknown"
            response_code = None
            result = None
            failure = "execution_unknown"
            sent = False
            awaiting_commit = False
            interrupted = False
            try:
                if time.monotonic() >= end:
                    status, failure = "not_sent_deadline", "time_limit"
                else:
                    connection = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    connection.settimeout(max(0.001, end - time.monotonic()))
                    with self.lock:
                        self.socket, self.active = connection, (key, cleanup)
                        self.decisions[key] = "preparing"
                    connection.connect((self.host, self.port))
                    connection.setblocking(False)
                    binding_end = None
                    if self.resource_guard is not None:
                        try:
                            if self.accepted_peer is not None:
                                self.accepted_peer(connection,end)
                            binding_end = self.resource_guard(end)
                            if type(binding_end) is not float or not math.isfinite(binding_end):
                                raise ValueError('driver_run_binding_unverified')
                            if time.monotonic()>=end:raise ValueError('driver_run_provider_deadline')
                        except (ValueError,OSError,Halt) as exc:
                            with self.lock:
                                status='not_sent_binding_invalid'
                                self.quarantined=True
                                self.decisions[key]=status
                                failure=(str(exc) if str(exc) in {
                                    'driver_run_lease_changed','driver_run_selection_changed','resource_console_changed',
                                    'driver_run_binding_expired','guest_selection_peer_changed','driver_run_binding_released',
                                    'driver_run_provider_deadline'} else 'driver_run_binding_unverified')
                                raise Halt(failure) from exc
                    commit=getattr(self.resource_guard,'commit',None)
                    awaiting_commit=commit is not None
                    with self.lock, (commit(min(binding_end,end)) if commit is not None else nullcontext()):
                        if bridge is not None:
                            bridge.before_outer(cleanup)
                        if scoped:
                            reader = self.peer_bridge.observations
                            if reader is None or binding_end is None:
                                raise ValueError('driver_observation_scope')
                            operation = reader.prepare(method, path, payload, category)
                            if adjacent is not None:
                                if (reader is not previous_reader or operation != 'inventory'
                                        or not reader.focused or reader.source is not None):
                                    raise Halt('driver_selection_boundary')
                                # Reuse neither a stale selection nor its budget.
                                end = min(end, reader.until)
                        awaiting_commit=False
                        # Last controllable boundary: all disk/queue/connect work
                        # finished; this one send is nonblocking, with no retry.
                        now = time.monotonic()
                        if binding_end is not None and now >= binding_end:
                            status, failure = 'not_sent_binding_invalid', 'driver_run_binding_expired'
                            self.quarantined = True
                            self.decisions[key] = status
                            raise Halt(failure)
                        if now >= end or not cleanup and self.revoked:
                            status, failure = "not_sent_deadline", "time_limit"
                            self.decisions[key] = status
                        else:
                            self.may_have_sent = True
                            count = connection.send(wire)
                            sent = count > 0
                            self.decisions[key] = "pending"
                            if bridge is not None and count == len(wire):
                                bridge.dispatched(connection, method, path, nonce, min(binding_end,end))
                    if status != "not_sent_deadline":
                        if count != len(wire):
                            raise Halt("partial_http_send")
                        if binding_end is not None and binding_end < end:
                            end = binding_end
                            # Bound the entire response, not just each recv.
                            def interrupt(sock=connection):
                                try:sock.shutdown(socket.SHUT_RDWR)
                                except OSError:pass
                            binding_timer=threading.Timer(max(0,end-time.monotonic()),interrupt)
                            binding_timer.daemon=True
                            binding_timer.start()
                        if bridge is not None:
                            # The child awaits our reply. Pump on the lease owner
                            # thread, outside both the send lock and commit scope.
                            bridge.exchange(end, outer=connection)
                        if scoped:
                            expected = reader.exchange(operation, connection, nonce, end, delivery)
                        connection.settimeout(max(0.001, end - time.monotonic()))
                        response = http.client.HTTPResponse(connection)
                        response.begin()
                        response_code = response.status
                        lengths = response.headers.get_all("Content-Length", [])
                        encodings = response.headers.get_all("Transfer-Encoding", [])
                        if (lengths and (len(lengths)!=1 or not lengths[0].isascii()
                                        or not lengths[0].isdigit() or encodings)
                                or encodings and (len(encodings)!=1 or not response.chunked)):
                            raise Halt("invalid_http_framing")
                        raw = _body(response)
                        if len(raw) > 8 * 1024 * 1024:
                            raise Halt("response_too_large")
                        # A bounded HTTPResponse.read(n) may return a short
                        # prefix on EOF even when it is itself valid JSON.
                        if lengths and int(lengths[0]) != len(raw):
                            raise Halt("incomplete_http_response")
                        if scoped:
                            from .peer_bridge import _unique
                            result = json.loads(raw,object_pairs_hook=_unique)
                            if (response_code != 200 or json.dumps(result,sort_keys=True,allow_nan=False)
                                    != json.dumps(expected,sort_keys=True,allow_nan=False)):
                                raise Halt('driver_observation_unverified')
                        else:
                            result = json.loads(raw)
                        with self.lock:
                            if self.decisions[key] == "pending" and time.monotonic() < end:
                                self.decisions[key] = "completed"
                            else:
                                self.decisions[key] = "execution_unknown"
                            status = self.decisions[key]
                        if status == "completed":
                            failure = None if 200 <= response_code < 300 else "webdriver_http_error"
            except KeyboardInterrupt:
                # Preserve the already sealed decision, including a timely
                # completion, before propagating cancellation to the rule layer.
                interrupted = True
            except (OSError, ValueError, http.client.HTTPException, Halt):
                if awaiting_commit:
                    if status!='not_sent_binding_invalid':
                        status,failure='not_sent_binding_invalid','driver_run_binding_unverified'
                    self.quarantined=True
                # Connection/send uncertainty never becomes a successful action.
                if status!='not_sent_binding_invalid':failure = "execution_unknown"
            finally:
                if binding_timer is not None:
                    binding_timer.cancel()
                with self.lock:
                    self.active, self.socket = None, None
                    self.decisions[key] = status
                    if status == "execution_unknown" or cleanup and failure:
                        self.quarantined = True
                if connection is not None:
                    connection.close()
                if response is not None:
                    response.close()
            # A decision made in time is immutable even if persistence is slow.
            evidence=response_evidence(command, result) if status == "completed" else {}
            if cleanup and status == "completed":
                self.delete_accepted = response_code == 202
                evidence={"acknowledged": response_code == 200 and result == {"value": None},
                          "accepted": self.delete_accepted}
            try:
                self.journal.append("terminal", dispatch_id=key, status=status,
                                    transport_sent=sent, http_status=response_code,
                                    **({'reason':failure} if status=='not_sent_binding_invalid' else {}),
                                    evidence=evidence, observation={"allowed": False})
            except BaseException as note:
                if not interrupted and not failure:raise
                first=KeyboardInterrupt() if interrupted else Halt(failure)
                first.driver_cleanup_errors=[dict(phase='http_terminal',type=type(note).__name__,
                                                  reason='http_terminal_write_failed')]
                raise first from note
            if interrupted:
                raise KeyboardInterrupt()
            if failure:
                raise Halt(failure)
            self.last_completed_dispatch = key
            if scoped and operation == 'focus':
                self._focus_reader = reader
            if creating and sent and response_code == 200:
                self.creation_nonce = nonce
            if cleanup and sent and response_code == 200 and result == {"value": None}:
                self.cleanup_limit = end
                self.cleanup_exchange = (route, nonce, key, response_code)
            return result

    def close(self):
        self.closed = True
        self.expire()
        self.expire(True)
        self.timer.cancel()
        if self.cleanup_timer:
            self.cleanup_timer.cancel()
