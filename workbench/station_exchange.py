"""One local custody request. No discovery, inherited descriptors or signing."""
from contextlib import contextmanager
import json
import os
import re
import socket
import struct
import time

from . import station_deployment as dep
from .guest_baseline import ServiceGeneration


# Private, image-sealed build data only. The key is the approved station
# scope. Values are (absolute Unix socket path, peer euid; CDHash comes from the signed deployment).
_PEERS = {}
_OPS = ('issue','redeem','cancel')


def _require(ok):
    if not ok:
        raise ValueError('station_exchange_unconfirmed')


class _BoundReservation:
    """Local reservation identity, not a device capability or ready ticket."""
    def __init__(self, plan, body, proof, claim):
        self.generation = ServiceGeneration()
        self.plan, self.body, self.proof = plan, body, proof
        self.key, self.end = claim[13], claim[16]/1e9

    def withdraw(self):
        port=getattr(self,'port',None)
        if port is not None:port.withdraw()

    def bind(self,endpoint,sock,tid,end):
        _require(self.port.ticket.first==(endpoint,sock,tid) and not hasattr(self,'bound'))
        self.bound=endpoint,sock,tid
        return self.current(endpoint,tid,end)

    def current(self,endpoint,tid,end):
        _require(endpoint is self.bound[0] and tid==self.bound[2] and not self.port.stop.is_set())
        self.plan.final.current(end)
        self.port.ticket.bootstrap.check(*self.bound,end)
        if self.port.reader is not None:self.port.reader.check()
        return True

    def installed_on(self,endpoint,sock,tid,key,*args):
        from .helper_admission import PACKAGES
        _require(key==self.key and self.bound==(endpoint,sock,tid))
        take,challenge,end=(None,*args) if len(args)==2 else args
        self.current(endpoint,tid,end)
        batch=self.port.pull(challenge,end,take)
        self.current(endpoint,tid,end)
        return batch,{name:self.plan.grant for name in PACKAGES}

    def activation_stream(self,role,endpoint,sock,tid,key,watch,end):
        port=self.port
        _require(key==self.key and self.bound==(endpoint,sock,tid) and watch==port.ticket.watch)
        self.current(endpoint,tid,end)
        if role=='observer':return port.channel.stream
        _require(role=='runner' and port.peer is not None)
        return port.peer.stream

    def launch_peer(self,endpoint,tid,key,end):
        _require(key==self.key and self.current(endpoint,tid,end))
        return self.port.peer.launch(end)

    def peer_instance(self,endpoint,tid,key,end):
        from .peer_bridge import _CREATE
        _require(key==self.key and self.current(endpoint,tid,end))
        instance=self.port.peer
        instance.accept(end)
        return instance,instance.generation,_CREATE

    def owns_peer(self,handle,g,endpoint,tid,stream,end):
        instance=self.port.peer
        return (instance is handle and instance is not None and instance.ready.is_set()
                and instance.generation==g and self.current(endpoint,tid,end)
                and self.port.ticket.bootstrap.streams[2][0] is instance.stream)

    def observe_peer_exit(self,end):
        port=self.port
        instance=port.peer
        _require(port.ticket.bootstrap.result is not None and instance.session is not None)
        port.drain.terminal(end)
        return instance,instance.generation,instance.session

    def close_observer(self,endpoint,sock,tid,key,end):
        _require(key==self.key and self.bound==(endpoint,sock,tid))
        return self.port.close(end)

    def revoke(self):
        return self.plan.revoke_reservation(self.plan.resource,self.key,
                                            min(self.end,time.monotonic()+2))


def _frame(op,body,proof,end):
    _require(type(op) is int and 0<=op<=2 and type(body) is bytes and 0<len(body)<=16384)
    _require((type(proof) is bytes and 0<len(proof)<=1024) if op==1 else proof is None)
    proof = proof or b''
    return struct.pack('!4sBQHH',b'WBC1',op,int(end*1e9),len(body),len(proof))+body+proof


def _transfer(sock, frame, commit, end, *, retain=None):
    # A partial write is spent, not resumed. Do not hold the admission
    # locks during connection, authentication or the reply wait.
    sock.setblocking(False)
    with commit():
        dep._budget(end)
        _require(sock.send(frame)==len(frame))
    if retain is None:
        sock.shutdown(socket.SHUT_WR)

    def read(size):
        buf = bytearray()
        while len(buf)<size:
            sock.settimeout(dep._budget(end,cap=30))
            part = sock.recv(size-len(buf))
            _require(part)
            buf.extend(part)
        return bytes(buf)

    magic,op,size = struct.unpack('!4sBH',read(7))
    _require(magic==b'WBA1' and op==frame[4] and 0<size<=1024)
    reply = read(size)
    sock.settimeout(dep._budget(end,cap=30))
    if retain is not None:
        retain(sock)
    else:
        _require(sock.recv(1)==b'')
    dep._budget(end)
    return reply


def dispatch(op,body,proof,ticket,end,resource,grant,public,authenticate):
    frame = _frame(op,body,proof,end)
    scope = dep._sha(dep._encode([*dep._DOMAIN,dep._sha(public),resource,grant]))
    if scope not in _PEERS:
        raise ValueError('station_exchange_peer_missing')
    path,uid = _PEERS[scope]
    claim = json.loads(body)
    _require(type(claim) is list and len(claim)==18 and body==dep._encode(claim)
             and claim[:7]==list(dep._INTENT) and claim[8:10]==[resource,grant]
             and claim[12]==os.getpid())
    if op==2:
        # The native slot already owns these exact bytes, including on
        # reserve-response loss. Never require a still-live lease to fence it.
        receipt = dep._local_cancel(resource,claim[13],claim[14],end)
        _require(receipt is not None and receipt.settled.is_set() and ticket is None)
    else:
        current = getattr(dep._dispatch,'current',None)
        _require(current and current[0]==_OPS[op] and current[2] is body and current[3]==end)
        plan = current[4]
        _require(type(plan) is dep._Deployment and plan.policy[1]==scope
                 and plan.public==public and plan.nonce==claim[14] and plan.pin[1]==claim[7])
        if op==1:
            _require(type(ticket) is _BoundReservation and ticket.plan is plan and ticket.body is body
                     and ticket.proof is proof)
        else:
            _require(ticket is None)

    final = receipt.final if op==2 else plan.final
    frame = b'WBC2'+frame[4:17]+bytes.fromhex(final.digest)+frame[17:]
    cdhash = final.images[1][2]
    _require(final.policy[1]==scope and type(path) is str and path.startswith('/')
             and os.path.normpath(path)==path and len(os.fsencode(path))<104
             and type(uid) is int and uid==os.geteuid() and re.fullmatch('[a-f0-9]{40}',cdhash))

    @contextmanager
    def commit():
        if op==2:
            yield
        else:
            enrolled = (resource,grant,public,*plan.pin,plan.policy,plan.release)
            with dep._check_dispatch(_OPS[op],body,end,claim,enrolled):
                if op==1:
                    ticket.generation.check_live()
                yield

    # Reject withdrawn work before connecting as well as at actual send.
    with commit():
        dep._budget(end)
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as sock:
        sock.settimeout(dep._budget(end))
        sock.connect(path)
        _require(authenticate(sock.fileno(),uid,cdhash,end) is True)
        from .owner_activation import retain
        attach=None
        if op==1:
            def attach(peer):
                ticket.boot,ticket.attest=retain(peer,body,ticket.generation,final,end,withdraw=ticket.withdraw)
        reply = _transfer(sock,frame,commit,end,retain=attach)
    # station_provider and CustodyServer still verify the detached bytes
    # and arbitrate delivery. No peer-supplied object crosses this boundary.
    if op==0:
        return reply,_BoundReservation(plan,body,reply,claim)
    return reply
