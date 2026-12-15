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
            if op==9:
                # The closing peer may have written its last authenticated
                # record and exited before we consume those exact bytes.
                require(self.identity==_identity(self.stream))
                _remaining(end)
                self.lost.set()
            else:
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
    from contextlib import ExitStack
    end=min(end,budget)
    _remaining(end)
    pending=ExitStack()
    sock,check=pending.enter_context(endpoint.measurement(held,end))
    def commit(target,frame,limit):
        target.setblocking(False)
        def final():
            if hasattr(check,'retained'):check.retained(limit)
            else:check()
            require(target is sock and not _half_close(held)
                    and select.select([target,held],[],[target,held],0)==([],[],[]))
        write(target,frame,limit,final)
    with pending:
        _remaining(end)
        _service(sock,'host:tport:serial:'+serial,end,commit)
        require(struct.unpack('=Q',_recv(sock,8,end))[0]==tid)
        _remaining(end)
        stack.enter_context(pending.pop_all())
    return sock,commit,check


def attach(stack,endpoint,held,tid,serial,offer,reply,end,write,*,budget):
    from contextlib import ExitStack
    with ExitStack() as pending:
        limit=min(end,budget)
        sock,commit,_=selected(pending,endpoint,held,tid,serial,end,write,limit)
        _service(sock,'localabstract:wb.'+hashlib.sha256(offer.hello).hexdigest(),limit,commit)
        channel=Channel(sock,offer,reply,end)
        require(channel.call(0,b'',limit,commit)==b'')
        stack.enter_context(pending.pop_all())
        return channel,commit


class StatusDrain:
    """Single shell-v2 reader. Status is a public key transport, not a grant."""
    def __init__(self,sock,end):
        self.sock,self.identity,self.end=sock,_identity(sock),end
        self.ready,self.done=threading.Event(),threading.Event()
        self.ended=threading.Event()  # final status fences work before EOF
        self.response=self.result=None
        threading.Thread(target=self._run,daemon=True).start()

    def _run(self):
        import re
        try:
            output=bytearray()
            seen=0
            prefix=b'INSTRUMENTATION_STATUS: workbench_carrier='
            for _ in range(256):
                require(self.identity==_identity(self.sock))
                kind,n=struct.unpack('<BI',_recv(self.sock,5,self.end))
                require(0<n<=65536-len(output))
                require(kind in (1,3))
                part=_recv(self.sock,n,self.end)
                if kind==3:
                    self.ended.set()
                    require(part==b'\x00' and seen==1
                            and output.splitlines()[-1:]==[b'INSTRUMENTATION_CODE: -1']
                            and output.count(b'INSTRUMENTATION_CODE:')==1
                            and b'INSTRUMENTATION_FAILED' not in output
                            and b'INSTRUMENTATION_ABORTED' not in output
                            and b'shortMsg=' not in output)
                    self.sock.settimeout(_remaining(self.end))
                    require(self.sock.recv(1)==b'' and self.identity==_identity(self.sock))
                    self.result=hashlib.sha256(output).digest()
                    return
                # A stderr frame is already a failure, not an invitation
                # to wait for the final exit or a later success marker.
                require(kind==1)
                output.extend(part)
                if b'INSTRUMENTATION_CODE:' in output:
                    self.ended.set()
                require(not any(marker in output for marker in (
                    b'INSTRUMENTATION_FAILED', b'INSTRUMENTATION_ABORTED',
                    b'shortMsg=', b'INSTRUMENTATION_STATUS: stack=',
                    b'INSTRUMENTATION_STATUS_CODE: -')))
                lines=bytes(output).split(b'\n')[:-1]
                keys=[line[len(prefix):].rstrip(b'\r') for line in lines if line.startswith(prefix)]
                require(len(keys)<=1)
                if keys and not seen:
                    require(re.fullmatch(b'[0-9a-f]{194}',keys[0]))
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
                and not _half_close(self.sock) and not self.ended.is_set())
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
        self.drain=None
        self.peer=None

    def send(self,target,frame,end,final):
        with self.ticket._evidence(end):
            self.raw.plan.final.current(end)
            final()
            if self.reader is not None:self.reader.check()
            if self.channel is not None:self.channel.current(end)
            self.ticket.bootstrap.check(*self.ticket.first,end)
            with self.arbiter:
                require(not self.stop.is_set() and time.monotonic()<end)
                require(target.send(frame)==len(frame))

    def pull(self,challenge,end,take=None):
        require(not self.stop.is_set())
        if take is None:
            self.reader.check()
            batch=self.channel.call(4,bytes.fromhex(challenge),end,self.write)
            self.drain.phase=2
            return batch
        require(self.reader is None and self.channel is None)
        owner=self.raw
        final=owner.plan.final
        attempt=hashlib.sha256(owner.body).digest()
        offer=Offer(attempt,bytes.fromhex(final.digest),final.epoch,owner.boot)
        scope=(*self.ticket.first,self.serial)
        run_end=owner.end
        # The selection was already verified. Spend WBI1 before any launch,
        # so even an unknown instrumentation write has a cleanup owner.
        from contextlib import ExitStack
        from .peer_bridge import role_query,role_read
        with ExitStack() as checked:
            probe,commit,verify=selected(checked,*scope,run_end,self.send,end)
            query=role_query(True)
            from .first_site import Site
            if type(getattr(owner.plan,'host',None)) is Site:
                from .first_site import observer_check
                query+=observer_check(final.observer)
            _service(probe,query,end,commit)
            baseline=role_read(probe,end,True)
            verify()
            with self.ticket._evidence(end):
                owner.baseline(baseline,end)
        shell,dispatch,_=selected(self.stack,*scope,run_end,self.send,end)
        message=take(inventory_record=True)
        _service(shell,'shell,v2,raw:am instrument --user 0 -w -r --no-test-api-access -e wb_offer '+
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
        from .software_boot import PREFIX, verify_channel
        from .first_site import Site
        software=grant[:5]==b'WBLA2'
        if type(getattr(owner.plan,'host',None)) is Site:
            require(not software and grant[:5]==b'WBLA1')
            owner.plan.host.check_ticket(owner.plan,self.ticket,end)
        else:
            require(software==getattr(owner.plan,'grant','').startswith(PREFIX))
        require(grant[:37]==(b'WBLA2' if software else b'WBLA1')+self.channel.digest
                and grant[37:101]==message[42:106])
        if software:
            verify_channel(owner,grant,end)
            self.reader.check()
        require(not self.channel.call(1,grant,end,self.write))
        require(not self.channel.call(2,bytes.fromhex(challenge),end,self.write))
        batch=self.channel.call(3,message,end,self.write)
        self.drain=ClosePermit(self)
        return batch

    def withdraw(self):
        # Fence business writes permanently. A receive-complete reservation
        # keeps only its already armed drain on the exact original stream.
        with self.arbiter:
            if self.stop.is_set():return
            self.stop.set()
            if self.channel is not None and self.drain is None:
                self.channel.stream.shutdown(socket.SHUT_RDWR)

    def close(self,end):
        require(self.close_once.acquire(False))
        try:
            self.withdraw()
            require(self.drain is not None)
            if self.drain.phase==3:
                if self.drain.correlation is None:
                    self.drain.cleanup_inner(end)
                # op8 proves correlation, not a final idle observation.
                from .station_exchange import _BoundReservation
                if type(self.ticket.raw) is _BoundReservation:
                    count=len(self.ticket.raw.samples)
                    require(count in (2,3))
                    if count==2:
                        self.drain.final_idle(end)
            self.drain.finish(end)
            require(self.reader is not None and self.reader.done.wait(_remaining(end))
                    and self.reader.result is not None)
            _remaining(end)
            return True
        finally:
            self.stack.close()


class ClosePermit:
    """Original carrier and one reserved inner DELETE. No new work or retries."""
    def __init__(self,port):
        self.port=port
        self.channel=port.channel
        self.digest=self.channel.digest
        self.stream_id=_identity(self.channel.stream)
        self.shell=port.reader
        self.ticket=port.ticket
        self.lease=self.ticket._lease
        self.authority=self.ticket.generation
        self.first=self.ticket.first
        self.endpoint,held,self.tid=self.first
        self.daemon=self.endpoint.generation
        self.held_id=_identity(held)
        self.until=min(self.channel.end,self.ticket.run_ns/1e9)
        self.key=self.ticket.key
        self.pid=os.getpid()
        self.phase=1
        self.receipt=None
        self.lock=threading.Lock()
        self.spent=set()
        self.session=None
        self.correlation=None
        self.serial=port.serial
        self.delete_once=threading.Lock()
        self.idle_once=threading.Lock()
        self.confirmed=None

    def guard(self,end):
        p=self.port
        require(os.getpid()==self.pid and p.ticket is self.ticket and p.drain is self
                and p.channel is self.channel and self.channel.digest==self.digest
                and _identity(self.channel.stream)==self.stream_id and self.shell is p.reader
                and self.ticket.first is self.first and self.ticket._lease is self.lease
                and self.ticket.generation is self.authority and self.ticket.raw.generation is self.authority
                and self.lease.verification_key==self.key==self.ticket.key
                and self.lease.acquired and not self.lease.finished
                and self.lease.key==self.ticket.resource and self.endpoint.generation is self.daemon
                and _identity(self.first[1])==self.held_id
                and select.select([self.first[1]],[],[self.first[1]],0)==([],[],[]))
        self.daemon.check_live()
        _remaining(min(end,self.until))

    def _write(self,stream,wire,end):
        # The only accepted opcodes are encoded here, not supplied by a task.
        # Never hold these locks during a response wait.
        with self.daemon.sending(end):
            self.guard(end)
            self.shell.check()
            require(stream is self.channel.stream and not _half_close(stream)
                    and select.select([stream],[],[stream],0)==([],[],[]))
            _remaining(min(end,self.until))
            require(stream.send(wire)==len(wire))

    def _call(self,code,payload,end):
        end=min(end,self.until)
        self.guard(end)
        require(code in (7,8,9) and self.lock.acquire(False))
        try:
            require(code not in self.spent)
            self.spent.add(code)
            value=self.channel.call(code,payload,end,self._write)
            self.guard(end)
            return value
        finally:
            self.lock.release()

    def own(self,instance,generation,session,watch,marks):
        import re
        require(type(session) is str and re.fullmatch('[a-zA-Z0-9_-]{1,128}',session))
        require(self.session is None and self.phase==2 and not self.spent
                and self.ticket.handle is instance and generation==self.ticket.peer_generation
                and watch==self.ticket.watch and len(marks)==2 and 0<marks[0]<marks[1])
        self.session=(instance,generation,session,watch,marks)
        self.runner=self.ticket.bootstrap.streams[2]
        self.phase=3

    def match(self,instance,generation,session):
        b=self.ticket.bootstrap
        require(self.phase==3 and self.session[0] is instance is self.ticket.handle
                and generation==self.session[1]==self.ticket.peer_generation
                and session==self.session[2]==self.ticket.session
                and self.ticket.watch==self.session[3] and b.streams[2]==self.runner
                and _identity(self.runner[0])==self.runner[1])

    def claim_delete(self,instance,generation,session,end):
        # Both paths spend the SAME slot just before the HTTP write. A partial
        # write or lost reply permanently fences the fallback.
        self.match(instance,generation,session)
        self.guard(end)
        require(not self.ticket.bootstrap.ended.is_set() and not _half_close(self.runner[0])
                and not self.ticket.bootstrap.drained.is_set()
                and not _half_close(self.channel.stream) and self.delete_once.acquire(False))
        _remaining(min(end,self.until))

    def confirm_response(self,instance,generation,session,end):
        self.guard(end)
        self.match(instance,generation,session)
        require(self.delete_once.locked() and self.confirmed is None)
        self.confirmed=self.session

    def cleanup_inner(self,end):
        end=min(self.until,end)
        self.guard(end)
        require(self.port.stop.is_set() and self.phase==3 and self.correlation is None)
        instance,g,sid,_,_=self.session
        self.match(instance,g,sid)
        # The HTTP slot is shared with PeerBridge. A locked slot is never
        # replayable; only its complete, instance-bound reply authorizes op7.
        if not self.delete_once.locked():
            self._delete_http(instance,g,sid,end)
        require(self.confirmed is self.session)
        boot=self.ticket.bootstrap
        if 7 not in self.spent:
            self.received_delete(instance,g,sid,end)
        require('ack' in boot.spent and 7 in self.spent)
        if not boot.exit_once.locked():
            boot.finish_runner(end)
        require(boot.exit_confirmed)
        self.terminal(end)

    def _delete_http(self,instance,g,sid,end):
        from .peer_bridge import _DEVICE,_answer,_encode
        self.guard(end)
        require(self.port.stop.is_set() and not self.delete_once.locked())
        self.match(instance,g,sid)
        wire=_encode(b'DELETE /session/'+sid.encode('ascii')+b' HTTP/1.1',b'',b'Host: 127.0.0.1\r\n')
        with self.endpoint.measurement(self.first[1],end,cleanup=True) as (sock,identity):
            def send(target,data,limit):
                target.setblocking(False)
                with self.daemon.sending(limit):
                    identity()
                    self.shell.check()
                    self.guard(limit)
                    self.match(instance,g,sid)
                    require(target is sock and not self.delete_once.locked()
                            and not _half_close(self.runner[0]) and not _half_close(self.channel.stream)
                            and select.select([sock,self.channel.stream],[],[sock,self.channel.stream],0)==([],[],[]))
                    if data is wire:self.claim_delete(instance,g,sid,limit)
                    _remaining(limit)
                    require(sock.send(data)==len(data))
            _service(sock,'host:tport:serial:'+self.serial,end,send)
            require(struct.unpack('=Q',_recv(sock,8,end))[0]==self.tid)
            _service(sock,_DEVICE,end,send)
            send(sock,wire,end)
            _answer(sock,end,True,sid)
            identity()
            self.confirm_response(instance,g,sid,end)

    def claim_idle(self,end):
        # Shared at the actual query write. Never repeat an uncertain send.
        self.guard(end)
        self.match(*self.session[:3])
        raw=self.ticket.raw
        first,daemon,authority,lease=raw.sample_origin
        require(raw.port is self.port and first is self.first and daemon is self.daemon
                and authority is self.authority and lease is self.lease
                and self.correlation is not None and len(raw.samples)==2
                and raw.samples[0]==raw.samples[1] and self.idle_once.acquire(False))

    def final_idle(self,end):
        # Independent evidence after business withdrawal. No publish of
        # business results, grant renewal or lease release on this path.
        from .peer_bridge import role_query,role_read
        self.guard(end)
        require(self.correlation is not None and self.port.stop.is_set()
                and self.lock.acquire(False))
        try:
            require(not self.idle_once.locked())
            with self.endpoint.measurement(self.first[1],end,cleanup=True) as (sock,identity):
                def send(target,data,limit,*,idle=False):
                    target.setblocking(False)
                    with self.daemon.sending(limit):
                        identity()
                        self.shell.check()
                        self.guard(limit)
                        self.match(*self.session[:3])
                        require(target is sock and not _half_close(self.channel.stream)
                                and select.select([sock],[],[sock],0)==([],[],[]))
                        _remaining(limit)
                        if idle:self.claim_idle(limit)
                        require(sock.send(data)==len(data))
                _service(sock,'host:tport:serial:'+self.serial,end,send)
                require(struct.unpack('=Q',_recv(sock,8,end))[0]==self.tid)
                _service(sock,role_query(False),end,lambda *args:send(*args,idle=True))
                ids=role_read(sock,end,False)
                identity()
                self.guard(end)
                require(self.ticket.raw.samples==[ids,ids])
                self.cleanup_idle=ids
        finally:
            self.lock.release()

    def received_delete(self,instance,generation,session,end):
        require(self.confirmed is not None and self.confirmed is self.session)
        self.match(instance,generation,session)
        b=self.ticket.bootstrap
        require(not b.retiring and not b.ended.is_set() and not b.drained.is_set()
                and not _half_close(self.runner[0]))
        wire=(b'WBD1'+bytes.fromhex(self.ticket.watch)+hashlib.sha256(generation.encode()).digest()
              +bytes([len(session)])+session.encode('ascii'))
        b.retiring=True
        require(self._call(7,wire,end)==b'WBA2'+hashlib.sha256(wire).digest())
        self.match(instance,generation,session)
        b.spent.update(('delete','ack'))

    def terminal(self,end):
        from .mac_bootstrap import lifetime_receipt
        instance,g,sid,watch,start=self.session
        self.match(instance,g,sid)
        require('ack' in self.ticket.bootstrap.spent and self.ticket.bootstrap.result is not None)
        stamps=struct.unpack('!7Q',self._call(8,b'',end))
        keys=('bound','opened','created','started','deletePrepared','deleted','dead')
        record=dict(zip(keys,stamps),challenge=watch,session=sid)
        lifetime_receipt(record,watch,sid,(*start,stamps[5],stamps[6]))
        self.match(instance,g,sid)
        if type(instance) is RunnerInstance:
            boot=self.ticket.bootstrap
            require(boot.instrumentation_result==(self.runner[1],instance.nonce.hex().encode('ascii'),
                    (b'http_bound',b'delete_received'),boot.result))
            require(instance is self.port.peer and instance.port is self.port
                    and instance.session==sid and instance.started==start and instance.generation==g)
            self.guard(end)
        self.correlation=record
        return record

    def finish(self,end):
        require(self.phase in (1,2) or (self.phase==3 and self.correlation is not None))
        receipt=self._call(9,b'',end)
        require(receipt==b'WBCX'+bytes([self.phase])+self.digest)
        self.receipt=receipt


class RunnerInstance:
    """One prepared tport and one committed AndroidJUnitRunner invocation."""
    def __init__(self,port,end):
        self.port=port
        self.ticket=port.ticket
        self.nonce=secrets.token_bytes(32)
        self.generation=hashlib.sha256(b'workbench/runner/1'+port.channel.digest+self.nonce).hexdigest()
        self.once=threading.Lock()
        self.ready=threading.Event()
        self.session=None
        self.started=None
        from contextlib import ExitStack
        with ExitStack() as pending:
            self.prepare(pending,port,end)
            port.stack.enter_context(pending.pop_all())

    def prepare(self,pending,port,end):
        self.stream,_,self.verify_stream=selected(pending,*self.ticket.first,port.serial,port.raw.end,port.send,end)
        self.identity=_identity(self.stream)
        self.stream.setblocking(False)
        # op5 is answered by the registered dynamic receiver on the Android
        # worker, NOT an assertion of runner readiness.
        deadline,=struct.unpack('!Q',port.channel.call(5,self.nonce,end,port.write))
        require(0<deadline<2**63)
        self.stream.setblocking(False)
        command=('shell,v2,raw:am instrument --user 0 -w -r --no-test-api-access '
                 '-e class io.appium.uiautomator2.server.test.AppiumUiAutomator2Server#startServer '
                 '-e workbench.runner.once.v1.launch '+self.nonce.hex()+
                 ' -e workbench.runner.once.v1.deadline '+str(deadline)+
                 ' io.appium.uiautomator2.server.test/androidx.test.runner.AndroidJUnitRunner')
        self.wire=(f'{len(command):04x}'+command).encode('ascii')

    def launch(self,end):
        # Caller already holds lease, daemon and sender commit locks.
        require(self.once.acquire(False))
        p=self.port
        self.verify_stream()
        p.raw.plan.final.current(end)
        p.reader.check()
        p.channel.current(end)
        self.ticket.bootstrap.check(*self.ticket.first,end)
        require(_identity(self.stream)==self.identity and not _half_close(self.stream)
                and select.select([self.stream],[],[self.stream],0)==([],[],[]))
        with p.arbiter:
            require(not p.stop.is_set() and p.peer is self)
            self.ticket.generation.check_live()
            _remaining(end)
            require(self.stream.send(self.wire)==len(self.wire))
        return self

    def accept(self,end):
        require(self.once.locked() and self.ticket.handle is self and
                _identity(self.stream)==self.identity)
        require(_recv(self.stream,4,end)==b'OKAY')
        self.verify_stream()
        _remaining(end)
        self.stream.setblocking(False)
        self.ticket.bootstrap.runner_nonce=self.nonce.hex().encode('ascii')
        self.ticket.bootstrap.ready_event=self.ready

    def created(self,sid,end):
        require(self.ready.is_set() and self.session is None and self.ticket.handle is self
                and self.ticket.peer_generation==self.generation)
        self.session=sid
        data=bytes.fromhex(self.generation)+sid.encode('ascii')
        marks=struct.unpack('!QQ',self.port.channel.call(6,data,end,self.port.write))
        self.port.drain.own(self,self.generation,sid,self.ticket.watch,marks)
        self.started=marks
