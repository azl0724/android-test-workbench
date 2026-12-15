"""Issuer-side consumer of one WBC1 reservation in an enrolled owner process.

No listener, path discovery, signing or transfer of Python objects. The owner
retains durable authorization, atomic consumption and cancellation by intent.
"""
from contextlib import contextmanager, ExitStack
import fcntl
from importlib.machinery import BuiltinImporter
import json
import os
import re
import socket
import struct
import sys
import threading
import time

from . import station_deployment as dep, station_receipt
from .custody_server import advance
from .custody_journal import Journal
from .device_lease import DeviceLease, operator_root


# Independently enrolled custodian build data, never learned from a request.
# policy -> (client uid, resource,
#            exact grant, issuer public PEM). No public client is enrolled.
_CLIENTS = {}
_JOURNALS = {}  # same sealed policy -> private, pre-initialized owner database
_NATIVE = '_workbench_custody_peer_v1'


def _check(ok):
    if not ok:
        raise ValueError('custody_receiver_unconfirmed')


def _hex(value):
    return type(value) is str and re.fullmatch('[0-9a-f]{64}',value)


def _read(sock,size,end):
    buf = bytearray()
    while len(buf)<size:
        sock.settimeout(dep._budget(end,cap=30))
        part,control,flags,_ = sock.recvmsg(size-len(buf))
        _check(part and not control and not flags & (socket.MSG_CTRUNC|socket.MSG_TRUNC))
        buf.extend(part)
    return bytes(buf)


def _request(sock,end,final=None):
    magic,op,ns,n,k = struct.unpack('!4sBQHH',_read(sock,17,end))
    if final is not None:
        _check(magic==b'WBC2' and _read(sock,32,end)==bytes.fromhex(final.digest))
    else:
        _check(magic==b'WBC1')
    _check(op in (0,1,2) and 0<n<=16384
           and (0<k<=1024 if op==1 else k==0))
    end = min(end,ns/1e9)
    body,proof = _read(sock,n,end),_read(sock,k,end)
    sock.settimeout(dep._budget(end,cap=30))
    if final is None or op!=1:
        _check(sock.recvmsg(1)[:3]==(b'',[],0))
    dep._budget(end)
    return op,ns,body,proof,end


def _claim(body,pid,uid,pin,resource,grant):
    row = json.loads(body)
    _check(type(row) is list and len(row)==18 and dep._encode(row)==body
           and dep._encode(row[:7])==dep._encode(dep._INTENT)
           and row[7:10]==[pin,resource,grant] and row[10] in ('run','retest')
           and all(_hex(row[i]) for i in (11,13,14))
           and type(row[12]) is int and row[12]==pid
           and type(row[15]) is int and type(row[16]) is int and 0<row[15]<=row[16]
           and type(row[17]) is list and len(row[17])==9
           and row[17][:2]==['workbench.held-lease/1',uid]
           and all(type(i) is int for i in row[17][1:]))
    return row


def _live(row,body,end):
    # Independent observation, not adoption of the operator's lock. The
    # station marker alone is never sufficient. The actual owner still
    # holds its lease across the request and rechecks before delivery.
    dep._budget(end)
    resource,key = row[8],row[13]
    suffix = dep._sha(('station:'+key).encode())
    with ExitStack() as stack:
        directory = operator_root()
        root = os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        stack.callback(os.close,root)
        info = os.fstat(root)
        DeviceLease.private(info,directory=True)
        def opened(name):
            fd = os.open(resource+name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=root)
            stack.callback(os.close,fd)
            meta = os.fstat(fd)
            DeviceLease.private(meta)
            return fd,meta
        lock,l = opened('.lock')
        state,s = opened('.state')
        marker,m = opened('.verification.'+suffix)
        expected = dict(schema='helper-admission-intent/1',device=resource,lease=key,
                        attempt=suffix,binding=dep._sha(body),status='reserved')
        _check(os.read(marker,4097)==json.dumps(expected).encode()
               and os.read(state,4097)==b'{"schema": "device-lease/1", "status": "active"}\n'
               and row[17][1:]==[os.getuid(),info.st_dev,info.st_ino,l.st_dev,l.st_ino,
                                   s.st_dev,s.st_ino,s.st_ctime_ns])
        for name,original in (('.lock',l),('.state',s),('.verification.'+suffix,m)):
            current = os.stat(resource+name,dir_fd=root,follow_symlinks=False)
            _check(os.path.samestat(original,current) and original.st_ctime_ns==current.st_ctime_ns)
        _check(os.path.samestat(info,directory.lstat()))
        # A release need not change any bytes or inode. Test exclusion
        # after all potentially blocking record and path observations.
        try:
            fcntl.flock(lock,fcntl.LOCK_SH|fcntl.LOCK_NB)
        except BlockingIOError:
            pass
        else:
            raise ValueError('custody_lease_not_held')
    dep._budget(end)


class _Attempt:
    """Under the owner's per-attempt lock; transitions confer no trust."""
    def __init__(self):
        self.stage = 'fresh'
        self.binding = self.proof = None

    def begin(self,op,binding,proof):
        _check(self.binding is None or self.binding==binding)
        if op==0:
            _check(self.stage=='fresh')
            self.stage = 'pending'
        elif op==1:
            _check(self.proof==proof)
            self.stage = advance(self.stage,'redeem')
        else:
            _check(op==2 and self.stage not in ('stopping','cancelled'))
            self.stage = 'stopping'
        self.binding = binding

    def commit(self,op,binding,reply):
        _check(self.binding==binding)
        if op==2:
            _check(self.stage=='stopping')
            self.stage = 'cancelled'
            self.proof = None
        else:
            _check(op in (0,1))
            self.stage = advance(self.stage,'issue' if op==0 else 'deliver')
            if op==0:
                self.proof = reply


class Receiver:
    """One attempt, potentially concurrent accepted streams. Never reset.

    The embedded authority supplies reserve(body,end), redeem(body,proof,end)
    and cancel(body,end). They return detached signature bytes, not decisions
    from the client. Each must enforce its deadline and persistent fence.
    """
    def __init__(self,policy,issuer):
        if policy not in dep._RELEASE_POLICY or policy not in _CLIENTS:
            raise ValueError('custody_client_not_enrolled')
        self.policy,self.enrollment = policy,_CLIENTS[policy]
        uid,resource,grant,public=self.enrollment
        _,image,cdhash=issuer.final.images[0]
        self.profile=(uid,cdhash,image,resource,grant,public)
        uid,cdhash,image,resource,grant,public = self.profile
        _check(type(uid) is int and uid==os.getuid()==os.geteuid()
               and re.fullmatch('[0-9a-f]{40}',cdhash) and _hex(image) and _hex(resource)
               and type(grant) is str and grant.strip() and len(grant)<=160
               and type(public) is bytes and 0<len(public)<=8192
               and public.startswith(b'-----BEGIN PUBLIC KEY-----\n'))
        fields = [dep._sha(public),resource,grant]
        _check(policy[1]==dep._sha(dep._encode([*dep._DOMAIN,*fields])))
        self.pin = dep._sha(dep._encode([*dep._DOMAIN,image,*fields]))
        _check(sys.flags.isolated and sys.flags.no_site and _NATIVE in sys.builtin_module_names)
        spec = BuiltinImporter.find_spec(_NATIVE)
        _check(spec and spec.loader is BuiltinImporter and spec.origin=='built-in')
        module = BuiltinImporter.create_module(spec)
        BuiltinImporter.exec_module(module)
        self.identity = module.identity
        self.issuer = issuer
        self.final=issuer.final
        _check(policy in _JOURNALS)
        self.journal = Journal(_JOURNALS[policy])
        _check(all(callable(getattr(issuer,name,None)) for name in ('reserve','redeem','cancel')))
        self.pid = os.getpid()
        self.lock = threading.Lock()
        self.attempt = _Attempt()

    @contextmanager
    def _locked(self,end):
        _check(self.pid==os.getpid() and self.lock.acquire(timeout=dep._budget(end)))
        try:
            dep._budget(end)
            self._profile_current()
            yield
        finally:
            self.lock.release()

    def _profile_current(self):
        _check(self.policy in dep._RELEASE_POLICY and _CLIENTS.get(self.policy)==self.enrollment
               and _JOURNALS.get(self.policy)==str(self.journal.path))

    def serve(self,peer,end):
        # The local service owns acceptance. Close this stream even on an
        # ambiguous failure. No retry and no diagnostic sent over the wire.
        with peer:
            _check(type(peer) is socket.socket and peer.family==socket.AF_UNIX
                   and peer.type==socket.SOCK_STREAM and time.monotonic()<end)
            uid,cdhash,_,resource,grant,public = self.profile
            identity = self.identity(peer.fileno(),uid,cdhash,end)
            _check(type(identity) is tuple and len(identity)==2 and identity[1])
            final=getattr(self,'final',None)
            op,ns,body,proof,end = _request(peer,end,final)
            if final is not None and op!=2:
                final.current(end)
                self.issuer.activation.check(end)
            row = _claim(body,identity[0],uid,self.pin,resource,grant)
            binding = identity,body
            if op!=2:
                _check(row[15]==ns)
                _live(row,body,end)
            with self._locked(end):
                self.attempt.begin(op,binding,proof)
            # Never take a database or filesystem wait under the state
            # lock. An authenticated cancel fences the attempt even if its
            # own durable stop times out. Only the cancel operation can then
            # proceed; a missing receipt is not a successful drain.
            if final is not None and op==2:
                self.issuer.activation.close(end)

            def current():
                _check(self.attempt.binding==binding and
                       self.attempt.stage==('pending','consuming','stopping')[op])
                dep._budget(end)

            def guard():
                if op!=2:
                    _live(row,body,end)
                with self._locked(end):
                    current()

            claim = self.journal.start(op,row[13],body,proof,end,guard=guard)
            self.journal.dispatch(op,claim,end,guard=guard)
            # The journal commit can block too. Once this decision wins,
            # an ambiguous operation remains spent and subject to fencing.
            invoke = (self.issuer.reserve,self.issuer.redeem,self.issuer.cancel)[op]
            guard()
            if op==0:
                reply = invoke(body,end)
                dep._verify(public,body,reply,lambda:dep._budget(end))
            else:
                reply = invoke(body,proof,end) if op==1 else invoke(body,end)
                _check(station_receipt.verify(public,'redeem' if op==1 else 'cancel',
                                              body,proof or None,reply,end) is True)
            if op!=2:
                _live(row,body,end)
            wire = struct.pack('!4sBH',b'WBA1',op,len(reply))+reply
            peer.setblocking(False)
            self.journal.complete(op,claim,reply,end,guard=guard)
            with self.journal.delivery(op,claim,end):
                if op!=2:
                    _live(row,body,end)
                with self._locked(end):
                    current()
                    if final is not None and op!=2:
                        final.current(end)
                        self.issuer.activation.check(end)
                        if op==1:
                            def authorize(transcript,limit):
                                return self.issuer.carrier(body,proof,row,transcript,limit)
                            wire+=self.issuer.activation.register(peer,body,end,authorize=authorize)
                        dep._budget(end)
                    _check(peer.send(wire)==len(wire))
                    self.attempt.commit(op,binding,reply)
            return op
