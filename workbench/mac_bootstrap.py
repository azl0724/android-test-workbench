"""Private attempt send capability, never a source of resource authority.

The transport token alone is not a live stream. Pin each actual descriptor
from its first custody handoff, reject replacement even with the same tport,
and never clear a stop bit. No discovery, service startup or policy here.
"""
import hashlib
import os
import re
import select
import socket
import threading
import time

from .guest_baseline import ServiceGeneration


def _need(condition):
    if not condition:
        raise ValueError('bootstrap_continuity_lost')


def _identity(stream):
    _need(type(stream) is socket.socket and stream.family == socket.AF_UNIX
          and stream.type == socket.SOCK_STREAM and stream.fileno() >= 0)
    stat = os.fstat(stream.fileno())
    return stream.fileno(), stat.st_dev, stat.st_ino


def _half_close(stream):
    # A peek can succeed on unread bytes even after shutdown(SHUT_WR).
    # Neither backend consumes the single reader's data.
    if hasattr(select,'POLLRDHUP'):
        poll=select.poll()
        poll.register(stream,select.POLLRDHUP)
        return bool(poll.poll(0))
    _need(hasattr(select,'kqueue'))
    from contextlib import closing
    with closing(select.kqueue()) as queue:
        event=select.kevent(stream.fileno(),filter=select.KQ_FILTER_READ,
                            flags=select.KQ_EV_ADD|select.KQ_EV_ENABLE)
        return any(row.flags & (select.KQ_EV_EOF|select.KQ_EV_ERROR)
                   for row in queue.control([event],1,0))


class MacBootstrapTicket:
    """Local part of one issued ticket; no independent ready() or grant."""
    def __init__(self, generation, resource, key, end_ns):
        _need(type(generation) is ServiceGeneration and type(end_ns) is int)
        self.authority = generation
        self.resource, self.key, self.end_ns = resource, key, end_ns
        self.pid = os.getpid()
        self.stopped = threading.Event()
        self.bound = threading.Lock()
        self.streams = ()
        self.spent = set()
        self.retiring = False
        self.drained = threading.Event()
        self.reader = None
        self.result = None
        self.exit_once = threading.Lock()
        self.exit_confirmed = False
        self.ended = threading.Event()

    def stop(self):
        # Does not release the lease or prevent attributable local cleanup.
        self.stopped.set()

    def bind(self, lease, endpoint, selected, tid, end):
        # Called under lease -> daemon -> authority in IssuedTicket.selection.
        _need(self.bound.acquire(False))
        try:
            _need(endpoint.sealed is True and type(tid) is int and 0 < tid < 2**64)
            self.lease, self.endpoint, self.tid = lease, endpoint, tid
            self.daemon = endpoint.generation
            _need(type(self.daemon) is ServiceGeneration and self.daemon is not self.authority)
            self.streams = ((selected, _identity(selected)),)
            self.check(endpoint, selected, tid, end)
        except BaseException:
            self.stop()
            raise

    def check(self, endpoint, selected, tid, end):
        try:
            _need(not self.stopped.is_set() and self.pid == os.getpid() and self.streams
                  and endpoint is self.endpoint and selected is self.streams[0][0]
                  and type(tid) is int and tid == self.tid and endpoint.generation is self.daemon
                  and self.lease.acquired and not self.lease.finished
                  and self.lease.verification_key == self.key and self.lease.key == self.resource)
            # No read or consume. HUP, including EOF behind buffered data,
            # invalidates the attempt; the held selection must also be silent.
            poll = select.poll()
            # Once DELETE is committed no further business is permitted.
            # Runner EOF is then expected. Its original descriptor remains
            # pinned for the independent exit reader, never a new stream.
            for index,(stream, identity) in enumerate(self.streams):
                _need(_identity(stream) == identity)
                if index == 2 and self.retiring:
                    continue
                _need(not _half_close(stream))
                poll.register(stream, select.POLLIN if stream is selected else 0)
                if index==2 and self.reader is not None:
                    _need(not self.ended.is_set() and not self.drained.is_set())
                    continue  # sole reader owns runner data; poll still checks HUP
                if index and select.select([stream],[],[],0)[0]:
                    _need(stream.recv(1,socket.MSG_PEEK | socket.MSG_DONTWAIT))
            _need(not poll.poll(0))
            self.daemon.check_live()
            self.authority.check_live()
            _need(not self.stopped.is_set() and time.monotonic() < end
                  and time.monotonic_ns() < self.end_ns)
        except BaseException:
            self.stop()
            raise

    def retain(self, role, stream, end):
        # Only the authenticated owner can attach the two original streams,
        # in order, while holding both generations. Never accept a reconnect.
        try:
            _need((role,len(self.streams)) in (('observer',1),('runner',2)))
            identity = _identity(stream)
            _need(all(s is not stream and prior != identity for s,prior in self.streams))
            self.streams += ((stream, identity),)
            self.check(self.endpoint,self.streams[0][0],self.tid,end)
        except BaseException:
            self.stop()
            raise

    def confirm_delete(self, challenge, generation, session, end):
        # The caller holds the same send permit as for the peer. Only the
        # fixed receipt may go to the original, already authenticated channel.
        _need(len(self.streams)==3 and 'delete' not in self.spent)
        _need(type(challenge) is str and re.fullmatch('[a-f0-9]{64}', challenge)
              and type(generation) is str and 0 < len(generation) <= 128
              and type(session) is str and re.fullmatch('[A-Za-z0-9_-]{1,128}',session))
        frame=(b'WBD1'+bytes.fromhex(challenge)+hashlib.sha256(generation.encode()).digest()
               +bytes([len(session)])+session.encode('ascii'))
        stream=self.streams[1][0]
        _need(not stream.getblocking() and select.select([stream],[],[stream],0)==([],[],[]))
        self.check(self.endpoint,self.streams[0][0],self.tid,end)
        self.spent.add('delete')
        self.retiring=True
        try:
            _need(stream.send(frame)==len(frame))
        except BaseException:
            self.stop()
            raise
        return hashlib.sha256(frame).digest()

    def acknowledged(self, digest, end):
        from .guest_baseline import _recv
        stream=self.streams[1][0]
        try:
            _need('delete' in self.spent and 'ack' not in self.spent)
            self.spent.add('ack')
            _need(_recv(stream,36,min(end,self.end_ns/1e9))==b'WBA2'+digest)
        except BaseException:
            self.stop()
            raise
        finally:
            stream.setblocking(False)

    def start_drain(self):
        # Called immediately after retaining the original stream. No
        # duplicate reader and no replacement FD, even after a read error.
        _need(len(self.streams)==3 and self.reader is None)
        def drain():
            try:
                result=self._read_result(self.end_ns/1e9)
                if self.retiring:
                    self.result=result
                else:
                    self.stop()
            except (ValueError,OSError):
                self.stop()
            finally:
                self.drained.set()
        self.reader=threading.Thread(target=drain,daemon=True)
        self.reader.start()

    def finish_runner(self,end):
        _need(self.retiring and 'ack' in self.spent and self.exit_once.acquire(False))
        deadline=min(end,self.end_ns/1e9)
        _need(self.reader is not None and self.drained.wait(max(0,deadline-time.monotonic())))
        sock,identity=self.streams[2]
        _need(_identity(sock)==identity and self.result is not None and time.monotonic()<deadline)
        self.exit_confirmed=True
        return self.result

    def _read_result(self, end):
        """Consume the original shell-v2 -w stream once. Not proof of death.

        The live channel owns the reader until handoff. No stdout is logged.
        A full instrumentation result, shell exit and EOF are all required.
        """
        from .guest_baseline import _remaining
        import struct
        sock, identity = self.streams[2]
        _need(_identity(sock) == identity)
        deadline = min(end, self.end_ns / 1e9)
        def take(n):
            buf=bytearray()
            while len(buf)<n:
                _need(select.select([sock],[],[],_remaining(deadline))[0])
                _need(_identity(sock)==identity)
                part=sock.recv(n-len(buf),socket.MSG_DONTWAIT)
                _need(part)
                buf.extend(part)
            return bytes(buf)
        output = bytearray()
        nonce=getattr(self,'runner_nonce',None)
        observed=[]
        stderr=0
        for _ in range(256):
            kind, size = struct.unpack('<BI', take(5))
            if kind == 3:
                self.ended.set()
                if not self.retiring:self.stop()
                _need(size == 1 and take(1) == b'\0')
                _need(select.select([sock],[],[],_remaining(deadline))[0])
                _need(_identity(sock)==identity and sock.recv(1,socket.MSG_DONTWAIT)==b'')
                lines = output.splitlines()
                if nonce is not None:
                    _need(not stderr and observed==[b'http_bound',b'delete_received']
                          and not any(s.startswith((b'INSTRUMENTATION_STATUS_CODE: -',
                                                    b'INSTRUMENTATION_STATUS: stack=')) for s in lines))
                _need(lines and lines[-1] == b'INSTRUMENTATION_CODE: -1'
                      and sum(s.startswith(b'INSTRUMENTATION_CODE:') for s in lines) == 1
                      and not any(s.startswith((b'INSTRUMENTATION_FAILED', b'INSTRUMENTATION_ABORTED',
                                               b'INSTRUMENTATION_RESULT: shortMsg=')) for s in lines))
                _remaining(deadline)
                digest=hashlib.sha256(output).digest()
                if nonce is not None:
                    # Preserve the actual shell-v2 facts separately. Neither
                    # this result nor a Binder death says the packages are idle.
                    self.instrumentation_result=(identity,nonce,tuple(observed),digest)
                return digest
            _need(kind in (1,2) and 0 < size <= 65536-len(output)-stderr)
            piece=take(size)
            if kind==2:
                stderr+=len(piece)
                self.stop()
                continue
            output.extend(piece)
            # Evaluate the entire frame before publishing http_bound. A
            # final status is irreversible even while shell-v2 remains open.
            if b'INSTRUMENTATION_CODE:' in output:
                self.ended.set()
                if not self.retiring:self.stop()
            if nonce is not None:
                if any(marker in output for marker in (b'INSTRUMENTATION_FAILED',
                        b'INSTRUMENTATION_ABORTED',b'shortMsg=',b'INSTRUMENTATION_STATUS: stack=',
                        b'INSTRUMENTATION_STATUS_CODE: -')):
                    self.stop()
                    continue
                prefix=b'INSTRUMENTATION_STATUS: workbench_'
                seen=[]
                for line in bytes(output).split(b'\n')[:-1]:
                    if line.startswith(prefix):
                        name,sep,value=line[len(prefix):].rstrip(b'\r').partition(b'=')
                        _need(sep and value==nonce)
                        seen.append(name)
                _need(seen in ([],[b'http_bound'],[b'http_bound',b'delete_received']))
                if len(seen)==2:_need(self.retiring)
                if seen and not observed and not stderr and not self.ended.is_set():
                    _need(not self.stopped.is_set() and not _half_close(sock))
                    self.ready_event.set()
                observed=seen
        raise ValueError('runner_exit_unconfirmed')


def lifetime_receipt(record, watch, session, marks):
    """Check the original cross-process receipt, not just derived phase labels."""
    names=('bound','opened','created','started','deletePrepared','deleted','dead')
    _need(type(record) is dict and set(record)=={'session','challenge',*names}
          and record['challenge']==watch and record['session']==session)
    times=tuple(record[name] for name in names)
    _need(all(type(t) is int and 0<t<2**63 for t in times)
          and all(a<b for a,b in zip(times,times[1:]))
          and (times[1],times[3],times[5],times[6])==marks)
    return watch,session,*times
