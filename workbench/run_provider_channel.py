"""Bounded client for an already trusted coordinator. No connector or trust root.

Only the internal verifier can supply this attempt-owned, preconnected Unix
stream. Never acquire a provider/FD from task JSON, argv or the environment.
The peer must revoke its reservation on EOF. A timeout never means clean.
"""
import json
import select
import socket
import struct
import time
from contextlib import contextmanager, nullcontext


class RunProviderChannel:
    def __init__(self,sock):
        if type(sock) is not socket.socket or sock.family!=socket.AF_UNIX or sock.type!=socket.SOCK_STREAM:
            raise ValueError('driver_run_coordinator_transport')
        sock.getpeername()
        sock.setblocking(False)
        self.sock=sock
        self.seq=0

    def exchange(self,operation,fields,end):
        def remaining():
            left=end-time.monotonic()
            if left<=0:raise ValueError('driver_run_provider_deadline')
            return left
        def ready(write):
            r,w,_=select.select([] if write else [self.sock],[self.sock] if write else [],[],remaining())
            remaining()
            if not (r or w):raise ValueError('driver_run_provider_deadline')
        def read(size):
            b=bytearray()
            while len(b)<size:
                ready(False)
                part=self.sock.recv(size-len(b))
                if not part:raise ValueError('driver_run_provider_closed')
                b.extend(part)
            return bytes(b)
        try:
            remaining()
            self.seq+=1
            frame=[self.seq,operation,fields]
            if hasattr(self,'coordinator'):
                frame.append(end)  # same-process monotonic clock, never extend the lease
            raw=json.dumps(frame,allow_nan=False,separators=(',',':')).encode()
            if len(raw)>16384:raise ValueError('driver_run_provider_frame')
            wire=struct.pack('!I',len(raw))+raw
            ready(True)
            guard=nullcontext()
            if hasattr(self,'coordinator') and operation in ('bind','check','helper_authority','started','terminal'):
                guard=self.coordinator.commit(end,binding=operation=='bind')
            with guard:
                remaining()
                if self.sock.send(wire)!=len(wire):raise ValueError('driver_run_provider_short_write')
            n,=struct.unpack('!I',read(4))
            if not 0<n<=16384:raise ValueError('driver_run_provider_frame')
            def unique(pairs):
                result=dict(pairs)
                if len(result)!=len(pairs):
                    raise ValueError('driver_run_provider_duplicate')
                return result
            reply=json.loads(read(n),object_pairs_hook=unique)
            remaining()
            if (operation=='release' and type(reply) is list and len(reply)==3
                    and type(reply[0]) is int and reply[:2]==[self.seq,operation] and reply[2] is False):
                raise ValueError('driver_run_release_denied')
            if (type(reply)!=list or len(reply)!=3 or type(reply[0])!=int or
                    reply[:2]!=[self.seq,operation] or
                    (type(reply[2]) is not dict if operation in ('started','terminal','helper_authority') else reply[2] is not True)):
                raise ValueError('driver_run_binding_unverified')
            return reply[2]
        except BaseException:
            self.sock.close()  # Discard partial/late responses; never retry.
            raise

    @contextmanager
    def phase(self,begin,fields,finish,end,*,startup_end=None):
        try:self.exchange(begin,fields,end if startup_end is None else min(end,startup_end))
        except BaseException as exc:
            if begin=='reserve':
                exc.driver_provider_release={'status':'unconfirmed','reason':'reservation_unknown'}
            raise
        try:yield
        except BaseException as first:
            receipt={'status':'not_sent','reason':'channel_closed'}
            if self.sock.fileno()>=0:
                try:
                    self.exchange(finish,{},end)
                    receipt={'status':'confirmed'}
                except BaseException as cleanup:
                    first.add_note(f'{finish}: {type(cleanup).__name__}')
                    denied=isinstance(cleanup,ValueError) and str(cleanup)=='driver_run_release_denied'
                    receipt={'status':'denied' if denied else 'unconfirmed',
                             'reason':'driver_run_release_denied' if denied else type(cleanup).__name__}
            if finish=='release':
                first.driver_provider_release=receipt
            raise
        else:
            if self.sock.fileno()<0:raise ValueError('driver_run_provider_closed')
            self.exchange(finish,{},end)
