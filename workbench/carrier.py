"""One Observer channel. A proof of key possession is not a lease."""
import hashlib
import hmac
import os
import secrets
import select
import socket
import struct
import threading
import time

from .guest_baseline import _recv, _remaining, _service
from .mac_bootstrap import _identity, _half_close

_DOMAIN=b'workbench/carrier/1:mac:observer'
_HEADER=struct.Struct('!4sBQB H')
_LIMIT=4096


def require(value):
    if not value:
        raise ValueError('carrier_unconfirmed')


def _mac(key,data):
    return hmac.digest(key,data,'sha256')


class Offer:
    """The public offer travels only in the selected instrumentation request."""
    def __init__(self,attempt,manifest,epoch,boot):
        from . import _mac_attended as native
        require(all(type(x) is bytes and len(x)==32 for x in (attempt,manifest,boot))
                and type(epoch) is int and 0<epoch<2**63)
        self.key,public=native._channel_key()
        self.hello=attempt+manifest+struct.pack('!Q',epoch)+boot+secrets.token_bytes(32)+public
        self.once=threading.Lock()
        self.pid=os.getpid()

    def exchange(self,reply):
        from . import _mac_attended as native
        require(self.pid==os.getpid() and self.once.acquire(False))
        require(type(reply) is bytes and len(reply)==97 and reply[32]==4
                and reply[32:]!=self.hello[-65:])
        digest=hashlib.sha256(_DOMAIN+self.hello+reply).digest()
        prk=_mac(digest,native._channel_derive(self.key,reply[32:]))
        return digest,tuple(_mac(prk,_DOMAIN+bytes([role,1])) for role in (1,2))


class Channel:
    """One synchronous record owner. A partial frame permanently spends it."""
    def __init__(self,stream,offer,reply,end):
        self.stream=stream
        self.identity=_identity(stream)
        self.end=end
        self.digest,self.keys=offer.exchange(reply)
        self.serial=threading.Lock()
        self.count=0
        self.lost=threading.Event()

    def current(self,end):
        require(not self.lost.is_set() and self.identity==_identity(self.stream)
                and not _half_close(self.stream))
        _remaining(min(end,self.end))

    def call(self,op,payload,end,write):
        require(self.serial.acquire(False))
        try:
            end=min(end,self.end)
            self.current(end)
            require(type(op) is int and 0<=op<=9 and (self.count==0)==(op==0)
                    and type(payload) is bytes and len(payload)<=_LIMIT)
            self.count+=1
            frame=_HEADER.pack(b'WBC3',1,self.count,op,len(payload))+payload
            self.stream.setblocking(False)
            write(self.stream,frame+_mac(self.keys[0],self.digest+frame),end)
            head=_recv(self.stream,_HEADER.size,end)
            magic,direction,seq,kind,n=_HEADER.unpack(head)
            require((magic,direction,seq,kind)==(b'WBC3',2,self.count,op) and n<=_LIMIT)
            data=_recv(self.stream,n,end)
            tag=_recv(self.stream,32,end)
            require(hmac.compare_digest(tag,_mac(self.keys[1],self.digest+head+data)))
            self.current(end)
            return data
        except BaseException:
            self.lost.set()
            raise
        finally:
            self.stream.setblocking(False)
            self.serial.release()


def selected(stack,endpoint,held,tid,serial,end,write,budget):
    """Open a queue slot under the existing owner, recheck its actual tport."""
    sock,check=stack.enter_context(endpoint.measurement(held,end))
    def commit(target,frame,limit):
        target.setblocking(False)
        def final():
            check()
            require(target is sock and not _half_close(held)
                    and select.select([target,held],[],[target,held],0)==([],[],[]))
        write(target,frame,limit,final)
    end=min(end,budget)
    _service(sock,'host:tport:serial:'+serial,end,commit)
    require(struct.unpack('=Q',_recv(sock,8,end))[0]==tid)
    return sock,commit


def attach(stack,endpoint,held,tid,serial,offer,reply,end,write,*,budget):
    sock,commit=selected(stack,endpoint,held,tid,serial,end,write,budget)
    _service(sock,'localabstract:wb.'+hashlib.sha256(offer.hello).hexdigest(),budget,commit)
    channel=Channel(sock,offer,reply,end)
    require(channel.call(0,b'',budget,commit)==b'')
    return channel,commit


class StatusDrain:
    """Single shell-v2 reader. Status is a public key transport, not a grant."""
    def __init__(self,sock,end):
        self.sock,self.identity,self.end=sock,_identity(sock),end
        self.ready,self.done=threading.Event(),threading.Event()
        self.response=self.result=None
        threading.Thread(target=self._run,daemon=True).start()

    def _run(self):
        import re
        try:
            output=bytearray()
            err=0
            seen=0
            prefix=b'INSTRUMENTATION_STATUS: workbench_carrier='
            for _ in range(256):
                require(self.identity==_identity(self.sock))
                kind,n=struct.unpack('<BI',_recv(self.sock,5,self.end))
                require(0<n<=65536-len(output)-err)
                part=_recv(self.sock,n,self.end)
                if kind==3:
                    require(part==b'\x00' and not err and seen==1
                            and output.splitlines()[-1:]==[b'INSTRUMENTATION_CODE: -1']
                            and output.count(b'INSTRUMENTATION_CODE:')==1
                            and b'INSTRUMENTATION_FAILED' not in output
                            and b'INSTRUMENTATION_ABORTED' not in output
                            and b'shortMsg=' not in output)
                    self.sock.settimeout(_remaining(self.end))
                    require(self.sock.recv(1)==b'' and self.identity==_identity(self.sock))
                    self.result=hashlib.sha256(output).digest()
                    return
                if kind==2:
                    err+=n
                    continue
                require(kind==1)
                output.extend(part)
                lines=bytes(output).split(b'\n')[:-1]
                keys=[line[len(prefix):].rstrip(b'\r') for line in lines if line.startswith(prefix)]
                require(len(keys)<=1)
                if keys and not seen:
                    require(not err and re.fullmatch(b'[0-9a-f]{194}',keys[0]))
                    self.response=bytes.fromhex(keys[0].decode())
                    seen=1
                    self.ready.set()
        except (ValueError,OSError,struct.error):
            pass
        finally:
            self.done.set()
            self.ready.set()

    def check(self):
        require(not self.done.is_set() and self.identity==_identity(self.sock)
                and not _half_close(self.sock))
        _remaining(self.end)


class InventoryPort:
    """One selected generation. No CLI-supplied fd, payload, address or key."""
    def __init__(self,owner,ticket,serial):
        from contextlib import ExitStack
        self.raw=owner
        self.ticket=ticket
        self.serial=serial
        self.stack=ExitStack()
        self.stop=threading.Event()
        self.reader=self.channel=None
        self.arbiter=threading.Lock()
        self.close_once=threading.Lock()

    def send(self,target,frame,end,final):
        with self.ticket._evidence(end):
            self.raw.plan.final.current(end)
            final()
            if self.reader is not None:self.reader.check()
            self.ticket.bootstrap.check(*self.ticket.first,end)
            with self.arbiter:
                require(not self.stop.is_set() and time.monotonic()<end)
                require(target.send(frame)==len(frame))

    def pull(self,challenge,end,take=None):
        require(not self.stop.is_set())
        if take is None:
            self.reader.check()
            return self.channel.call(4,bytes.fromhex(challenge),end,self.write)
        require(self.reader is None and self.channel is None)
        owner=self.raw
        final=owner.plan.final
        attempt=hashlib.sha256(owner.body).digest()
        offer=Offer(attempt,bytes.fromhex(final.digest),final.epoch,owner.boot)
        scope=(*self.ticket.first,self.serial)
        run_end=owner.end
        # The selection was already verified. Spend WBI1 before any launch,
        # so even an unknown instrumentation write has a cleanup owner.
        shell,dispatch=selected(self.stack,*scope,run_end,self.send,end)
        message=take(inventory_record=True)
        _service(shell,'shell,v2,raw:am instrument --user 0 -w -r -e wb_offer '+
                 offer.hello.hex()+' workbench.diagnostics.observer/workbench.runner.BootstrapInstrumentation',
                 end,dispatch)
        self.reader=StatusDrain(shell,run_end)
        require(self.reader.ready.wait(_remaining(end)))
        self.reader.check()
        reply=self.reader.response
        self.channel,self.write=attach(self.stack,*scope,offer,reply,run_end,self.send,budget=end)
        if self.stop.is_set():
            self.channel.stream.shutdown(socket.SHUT_RDWR)
            raise ValueError('carrier_withdrawn')
        grant=owner.attest(offer.hello,reply,end)
        require(grant[:37]==b'WBLA1'+self.channel.digest and grant[37:101]==message[42:106])
        require(not self.channel.call(1,grant,end,self.write))
        require(not self.channel.call(2,bytes.fromhex(challenge),end,self.write))
        return self.channel.call(3,message,end,self.write)

    def withdraw(self):
        with self.arbiter:
            if self.stop.is_set():return
            self.stop.set()
            if self.channel is not None:
                self.channel.stream.shutdown(socket.SHUT_RDWR)

    def close(self,end):
        require(self.close_once.acquire(False))
        try:
            self.withdraw()
            require(self.reader is not None and self.reader.done.wait(_remaining(end))
                    and self.reader.result is not None)
            _remaining(end)
            return True
        finally:
            self.stack.close()
