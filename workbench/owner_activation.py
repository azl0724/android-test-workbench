"""One approved Owner boot, one authenticated Host generation. No signing API."""
from pathlib import Path
import os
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
    def __init__(self,final,release,end):
        self.final,self.release,self.end=final,release,end
        self.pid=os.getpid()
        self.body=dep._encode(['workbench.owner-boot/1',final.digest,final.epoch,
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
        if self.approval is not None:
            path,stamp=self.approval
            require(_stamp(path)==stamp)

    def register(self,peer,body,end):
        # Called once under Receiver's delivery lock on the authenticated
        # redemption stream. No different stream may acknowledge this stop.
        self.check(end)
        with self.lock:
            require(self.state=='active' and self.sender is None)
            self._current()
            dep._budget(min(end,self.end-dep.CLEANUP_SECONDS))
            self.sender=peer.dup()
            self.tag=self.id+bytes.fromhex(dep._sha(body))
            self.watch=threading.Thread(target=self._watch,daemon=True)
            self.watch.start()
            return self.tag+struct.pack('!Q',int(self.end*1e9))

    def _watch(self):
        try:
            # Unexpected input or channel loss is not a close acknowledgment.
            while True:
                left=self.end-dep.CLEANUP_SECONDS-time.monotonic()
                if left<=0 or select.select([self.sender],[],[],min(left,0.05))[0]:
                    break
                with self.lock:
                    if self.state!='active':return
                    self._current()
            with self.lock:
                if self.state=='active':self.state='closing'
        except (OSError,ValueError):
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


def retain(peer,body,generation,final,end):
    # Host side; only on the already authenticated connection. No socket
    # address, identity, authority or absolute budget comes from the task.
    token=read(peer,72,end)
    tag=token[:64]
    require(tag[32:]==bytes.fromhex(dep._sha(body)))
    expires=struct.unpack('!Q',token[64:])[0]/1e9
    require(time.monotonic()<expires<=time.monotonic()+dep.OWNER_SECONDS)
    owned=peer.dup()
    pid=os.getpid()
    def live():
        require(pid==os.getpid())
        final.current(expires)
        require(select.select([owned],[],[owned],0)==([],[],[]))
        dep._budget(expires)
    def monitor():
        try:
            require(select.select([owned],[],[],max(0,expires-time.monotonic()))[0])
            require(generation.revoke_until(expires))
            frame=read(owned,100,expires)
            require(frame[:68]==b'STOP'+tag)
            send(owned,b'DONE'+frame[4:],expires)
        except (OSError,ValueError,TimeoutError):
            pass
        finally:
            generation.revoke_until(expires)
            owned.close()
    try:
        generation.attach_sender(live,end)
        threading.Thread(target=monitor,daemon=True).start()
    except BaseException:
        generation.revoke_until(end)
        owned.close()
        raise
