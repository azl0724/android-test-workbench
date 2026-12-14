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
        self.origin=self.generation
        self.samples=[]
        self.detached=False
        self.admitted=False

    def ready(self,end):
        # Only the verified redemption exchange installs both the retained
        # monitor and the one-use proof callback. Never accept a reservation.
        plan=self.plan
        _require(not self.admitted and self.origin is self.generation and
                 plan.pid==os.getpid() and plan.issued.locked() and
                 type(getattr(self,'boot',None)) is bytes and len(self.boot)==32
                 and callable(getattr(self,'attest',None)))
        plan.final.current(end)
        plan.release.commit(end)
        self.origin.check_live()
        state=plan.reservation
        with state.decision:
            _require(not state.cancelled and state.owner is plan and state.key==self.key
                     and not self.admitted and time.monotonic()<end<=self.end)
            self.admitted=True
        return True

    def baseline(self,ids,end):
        port=self.port
        _require(self.admitted and not self.samples and len(ids)==3 and len(set(ids))==3
                 and port.ticket.key==self.key and self.origin is self.generation
                 and port.ticket.first==self.bound and time.monotonic()<end)
        self.sample_origin=(port.ticket.first,self.bound[0].generation,self.origin,port.ticket._lease)
        self.samples.append(ids[:2])

    def sample(self,ids,exiting,end):
        t=self.port.ticket
        first,daemon,authority,lease=self.sample_origin
        _require(t.first is first and self.bound[0].generation is daemon and t._lease is lease
                 and t.generation is authority is self.generation and t.key==self.key
                 and len(self.samples)==(2 if exiting else 1) and ids==self.samples[0])
        if exiting:
            _require(t.exited and self.port.drain.correlation is not None
                     and t.runner_result==t.bootstrap.result and t.runner_result is not None)
        else:
            _require(not t.launched and t.reads==2 and self.port.peer is None)
        self.current(self.bound[0],self.bound[2],end)
        self.samples.append(ids)

    def observe_android(self,op,end):
        from .helper_terminal import HELPERS
        from .carrier import RunnerInstance
        port=self.port
        t=port.ticket
        peer=port.peer
        drain=port.drain
        terminal=op=='terminal'
        _require(op in ('started','terminal') and type(peer) is RunnerInstance
                 and peer is t.handle and peer.started is not None and peer.ready.is_set()
                 and len(self.samples)==(3 if terminal else 2))
        first,daemon,authority,lease=self.sample_origin
        ep,_,tid=first
        _require(first is t.first and daemon is ep.generation and lease is t._lease
                 and authority is self.generation is t.generation and self.key==t.key)
        g,sid=peer.generation,peer.session
        _require(drain.session==(peer,g,sid,t.watch,peer.started) and g==t.peer_generation
                 and t.bootstrap.runner_nonce==peer.nonce.hex().encode('ascii'))
        events=[[label,pkg,self.key] for label in ('baseline_idle','preflight_stop_idle')
                for pkg in HELPERS]
        events.extend([['start',g,HELPERS[1]],['peer_post',g]])
        life=dict(challenge=t.watch,opened=peer.started[0],started=peer.started[1])
        row=dict(instance=peer,endpoint=ep,transport=tid,lease=self.key,generation=g,
                 session=sid,events=events,lifetime=life)
        if terminal:
            drain.match(peer,g,sid)
            record=drain.correlation
            _require(t.exited and t.delete_receipt=='confirmed' and t.runner_result is not None
                     and t.bootstrap.instrumentation_result==(drain.runner[1],t.bootstrap.runner_nonce,
                         (b'http_bound',b'delete_received'),t.runner_result)
                     and record['session']==sid and record['challenge']==t.watch)
            life.update(deleted=record['deleted'],dead=record['dead'])
            row['correlation']=dict(record)
            # The test component ran inside the server, not in a second PID.
            events.extend([['peer_delete',g],['exit',g],['instrumentation_finished',HELPERS[1],g],
                           ['terminal_idle',HELPERS[1],g],['server_exited',HELPERS[0],g],
                           ['terminal_idle',HELPERS[0],g]])
        else:
            _require(not t.bootstrap.retiring and not t.bootstrap.drained.is_set())
        self.current(ep,tid,end)
        return row

    def unbind(self,end):
        p=self.port
        t=p.ticket
        _require(not self.detached and t.first==self.bound and t.key==self.key
                 and t._lease.acquired and not t._lease.finished and not t.observer_pending)
        if p.reader is not None or t.observer_receipt is not None:
            _require(t.observer_receipt=='confirmed' and p.drain.receipt is not None
                     and p.reader.result is not None and p.close_once.locked())
        _require(not (t.launched or p.peer is not None) or
                 (t.terminal and t.exited and len(self.samples)==3))
        self.bound[0].generation.check_live()
        if not p.close_once.locked():
            p.withdraw()
            p.stack.close()
        self.origin.check_live()
        _require(time.monotonic()<end<=self.end)
        self.detached=True
        return True

    def release(self,end):
        # Local detach precedes the separate acknowledged Owner cancellation.
        _require(not hasattr(self,'bound') or self.detached)
        self.origin.check_live()
        _require(self.origin is self.generation and time.monotonic()<end<=self.end)
        self.withdraw()
        return True

    def withdraw(self):
        port=getattr(self,'port',None)
        if port is not None:port.withdraw()

    def bind(self,endpoint,sock,tid,end):
        _require(self.admitted and not self.detached and self.port.ticket.first==(endpoint,sock,tid) and not hasattr(self,'bound'))
        self.bound=endpoint,sock,tid
        return self.current(endpoint,tid,end)

    def current(self,endpoint,tid,end):
        _require(not self.detached and endpoint is self.bound[0] and tid==self.bound[2] and not self.port.stop.is_set())
        self.plan.final.current(end)
        self.port.ticket.bootstrap.check(*self.bound,end)
        self.origin.check_live()
        self.check_carrier(end)
        return True

    def check_carrier(self,end):
        p=self.port
        _require(not p.stop.is_set() and p.raw is self and p.ticket.raw is self)
        if p.reader is not None:p.reader.check()
        if p.channel is not None:p.channel.current(end)
        _require(time.monotonic()<end<=self.end)

    def installed_on(self,endpoint,sock,tid,key,*args):
        from .helper_admission import PACKAGES
        _require(key==self.key and self.bound==(endpoint,sock,tid))
        take,challenge,end=(None,*args) if len(args)==2 else args
        self.current(endpoint,tid,end)
        try:
            batch=self.port.pull(challenge,end,take)
        except BaseException:
            if self.port.drain is None:
                self.port.withdraw()
                self.port.stack.close()
            raise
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
