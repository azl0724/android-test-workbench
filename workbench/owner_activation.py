"""One approved Owner boot, one authenticated Host generation. No signing API."""
from pathlib import Path
import os
import hashlib
import socket
import secrets
import select
import stat
import struct
import threading
import time

from . import station_deployment as dep
from .deployment_identity import _measure, _stamp, require


def read(sock,n,end):
    result=bytearray()
    while len(result)<n:
        sock.settimeout(dep._budget(end,cap=dep.OWNER_SECONDS))
        data,control,flags,_=sock.recvmsg(n-len(result))
        require(data and not control and not flags)
        result.extend(data)
    dep._budget(end)
    return bytes(result)


def send(sock,frame,end):
    sock.setblocking(False)
    dep._budget(end)
    require(sock.send(frame)==len(frame))


class Boot:
    def __init__(self,final,release,end,*,software=False):
        self.final,self.release,self.end=final,release,end
        self.pid=os.getpid()
        domain='workbench.owner-boot/2+WBLA2' if software else 'workbench.owner-boot/2+WBLA1'
        self.body=dep._encode([domain,final.digest,final.epoch,
                               *final.policy,self.pid,secrets.token_hex(32),
                               time.monotonic_ns(),int(end*1e9)])
        self.id=bytes.fromhex(dep._sha(self.body))
        self.lock=threading.Lock()
        self.state='inactive'
        self.sender=None
        self.confirmed=threading.Event()
        self.watch=None
        self.approval=None

    def await_approval(self,journal):
        # Only the already enrolled private ledger directory. A fresh
        # challenge, never an executable policy or a restored active record.
        root=Path(journal).parent
        s=root.lstat()
        require(root.resolve(strict=True)==root and stat.S_ISDIR(s.st_mode)
                and s.st_uid==os.geteuid() and not s.st_mode & 0o077)
        request=root/('boot-'+self.id.hex()+'.request')
        response=request.with_suffix('.sig')
        with request.open('xb') as out:
            os.fchmod(out.fileno(),0o600)
            out.write(self.body)
            out.flush()
            os.fsync(out.fileno())
        while True:
            dep._budget(self.end)
            try:
                stamp=_stamp(response)
                sig=_measure(response,self.end,1024)
                require(stamp==_stamp(response))
                self.approval=response,stamp
            except FileNotFoundError:
                time.sleep(dep._budget(self.end,cap=0.05))
                continue
            self.approve(sig)
            return

    def approve(self,signature):
        with self.lock:
            require(self.state=='inactive')
            self.state='verifying'
        dep._verify(self.release,self.body,signature,lambda:dep._budget(self.end))
        self.final.current(self.end)
        with self.lock:
            require(self.state=='verifying' and self.pid==os.getpid() and time.monotonic()<self.end)
            self.state='active'

    def check(self,end):
        with self.lock:
            require(self.state=='active' and self.pid==os.getpid())
            try:
                self._current()
            except BaseException:
                self.state='closing'
                raise
            dep._budget(min(end,self.end))

    def _current(self):
        self.final.current(self.end)
        if hasattr(self,'operator'):
            self.operator.check(self.end)
        if hasattr(self,'software'):
            self.software.check(self.end)
        if self.approval is not None:
            path,stamp=self.approval
            require(_stamp(path)==stamp)

    def register(self,peer,body,end,*,authorize=None):
        # Called once under Receiver's delivery lock on the authenticated
        # redemption stream. No different stream may acknowledge this stop.
        self.check(end)
        with self.lock:
            require(self.state=='active' and self.sender is None)
            self._current()
            dep._budget(min(end,self.end-dep.CLEANUP_SECONDS))
            self.authorize=authorize
            self.sender=peer.dup()
            self.tag=self.id+bytes.fromhex(dep._sha(body))
            self.watch=threading.Thread(target=self._watch,daemon=True)
            self.watch.start()
            return self.tag+struct.pack('!Q',int(self.end*1e9))

    def _attest(self):
        # Only consume a complete fixed request, while STOP is excluded.
        # Never hold the arbiter over hardware or the approval lookup.
        with self.lock:
            require(self.state=='active' and self.authorize is not None)
            request=self.sender.recv(302,socket.MSG_PEEK|socket.MSG_DONTWAIT)
            require(request)
            if len(request)<302:
                return False
            require(self.sender.recv(302,socket.MSG_DONTWAIT)==request)
            authorize,self.authorize=self.authorize,None
        data=request[4:]
        prefix=self.tag[32:]+bytes.fromhex(self.final.digest)+struct.pack('!Q',self.final.epoch)+self.id
        require(request[:4]==b'WBA3' and data[:104]==prefix
                and data[136]==data[233]==4 and data[136:201]!=data[233:])
        limit=min(self.end-dep.CLEANUP_SECONDS,time.monotonic()+2)
        proof=authorize(hashlib.sha256(b'workbench/carrier/1:mac:observer'+data).digest(),limit)
        with self.lock:
            require(self.state=='active' and 109<len(proof)<=1133)
            self._current()
            send(self.sender,b'WBAP'+struct.pack('!H',len(proof))+proof,limit)
        return True

    def _watch(self):
        try:
            # Unexpected input or channel loss is not a close acknowledgment.
            while True:
                left=self.end-dep.CLEANUP_SECONDS-time.monotonic()
                if left<=0:break
                if select.select([self.sender],[],[],min(left,0.05))[0]:
                    if not self._attest():time.sleep(0.002)
                with self.lock:
                    if self.state!='active':return
                    self._current()
            with self.lock:
                if self.state=='active':self.state='closing'
        except Exception:
            with self.lock:
                self.state='closing' if self.state=='active' else self.state
        finally:
            try:
                if self.state=='closing':self.close(self.end)
            except (OSError,ValueError,TimeoutError):pass  # stays closing, never acknowledged

    def close(self,end):
        end=min(end,self.end)
        with self.lock:
            if self.state=='closed':
                return
            self.state='closing'
            if self.sender is None:
                # Nothing was delegated. This is not a sender receipt.
                return
            first=not hasattr(self,'fenced')
            self.fenced=True
        if first:
            try:
                challenge=self.tag+secrets.token_bytes(32)
                send(self.sender,b'STOP'+challenge,end)
                require(read(self.sender,100,end)==b'DONE'+challenge)
                with self.lock:
                    dep._budget(end)
                    self.state='closed'
                    self.confirmed.set()
            finally:
                self.sender.close()
        else:
            require(self.confirmed.wait(dep._budget(end,cap=dep.OWNER_SECONDS)))
            dep._budget(end)


def retain(peer,body,generation,final,end,*,withdraw=None):
    # Host side; only on the already authenticated connection. No socket
    # address, identity, authority or absolute budget comes from the task.
    token=read(peer,72,end)
    tag=token[:64]
    require(tag[32:]==bytes.fromhex(dep._sha(body)))
    expires=struct.unpack('!Q',token[64:])[0]/1e9
    require(time.monotonic()<expires<=time.monotonic()+dep.OWNER_SECONDS)
    owned=peer.dup()
    pid=os.getpid()
    received=threading.Event()
    pending=threading.Event()
    result=[]
    once=threading.Lock()
    def attest(hello,response,limit):
        limit=min(limit,expires)
        require(once.acquire(False) and len(hello)==201 and len(response)==97)
        with generation.sending(limit):
            live()
            pending.set()
            send(owned,b'WBA3'+hello+response,limit)
        require(received.wait(dep._budget(limit,cap=3)) and len(result)==1)
        generation.check_live()
        dep._budget(limit)
        return result.pop()
    def live():
        require(pid==os.getpid())
        final.current(expires)
        require(select.select([owned],[],[owned],0)==([],[],[]))
        dep._budget(expires)
    revoked=threading.Event()
    def fence():
        require(generation.revoke_until(expires))
        if withdraw is not None and not revoked.is_set():
            revoked.set()
            withdraw()
    def monitor():
        try:
            require(select.select([owned],[],[],max(0,expires-time.monotonic()))[0])
            # Never hide a pending STOP from live() by consuming it first.
            if pending.is_set() and owned.recv(1,socket.MSG_PEEK)==b'W':
                require(read(owned,4,expires)==b'WBAP')
                size=struct.unpack('!H',read(owned,2,expires))[0]
                require(109<size<=1133)
                result.append(read(owned,size,expires))
                received.set()
                require(select.select([owned],[],[],max(0,expires-time.monotonic()))[0])
            fence()
            kind=read(owned,4,expires)
            frame=kind+read(owned,96,expires)
            require(frame[:68]==b'STOP'+tag)
            send(owned,b'DONE'+frame[4:],expires)
        except (OSError,ValueError,TimeoutError):
            pass
        finally:
            try:fence()
            except (OSError,ValueError):pass
            received.set()
            owned.close()
    try:
        generation.attach_sender(live,end)
        threading.Thread(target=monitor,daemon=True).start()
        return tag[:32],attest
    except BaseException:
        generation.revoke_until(end)
        owned.close()
        raise
