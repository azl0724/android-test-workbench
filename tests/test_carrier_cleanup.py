"""Socketpairs, original sender monitor, temporary lease. No device or signing."""
import hashlib
import hmac
import socket
import struct
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
import unittest

import test_mac_bootstrap as bootstrap
import test_boot_identity as boot
from workbench import carrier
from workbench.owner_activation import retain


class CleanupTests(unittest.TestCase):
    def defer_runner(method):
        method.defer_runner=True
        return method

    def setUp(self):
        f=self.f=bootstrap.BootstrapTests()
        self.addCleanup(f.doCleanups)
        method=getattr(self,self._testMethodName)
        use_raw=getattr(method,'use_raw',False)
        def reservation(fixture):
            import os
            from workbench.station_deployment import _Reservation
            from workbench.station_exchange import _BoundReservation
            plan=Mock(pid=os.getpid(),reservation=_Reservation())
            plan.reservation.owner=plan
            plan.reservation.key=fixture.key
            raw=_BoundReservation(plan,b'synthetic',b'',[0]*13+[fixture.key,0,0,int(fixture.end*1e9)+1])
            self.register(raw.generation,raw.withdraw,fixture.end)
            raw.boot,raw.attest=self.sender
            return raw
        f.setUp(defer_runner=getattr(method,'defer_runner',False),
                reservation=reservation if use_raw else None)
        self.t=t=f.ticket
        self.end=f.f.end
        # Inject only the in-memory frame keys for the isolated wire model.
        keys=(bytes(range(32)),bytes(range(1,33)))
        offer=Mock()
        offer.exchange.return_value=(bytes(range(2,34)),keys)
        p=self.port=t.raw.port if use_raw else carrier.InventoryPort(t.raw,t,'synthetic')
        p.reader=Mock()
        p.channel=carrier.Channel(f.inbox,offer,None,self.end)
        p.channel.count=4
        p.drain=self.drain=carrier.ClosePermit(p)
        p.raw.port=p
        self.addCleanup(p.stack.close)
        self.ops=[]
        if not use_raw:self.register(t.generation,p.withdraw,self.end)
        self.addCleanup(self.stop)

    def register(self,generation,withdraw,end):
        g=boot.BootTests()
        self.addCleanup(g.doCleanups)
        g.setUp()
        g.activate()
        self.owner=g.boot
        a,b=socket.socketpair()
        with a,b:
            a.sendall(g.boot.register(a,b'synthetic',end))
            self.sender=retain(b,b'synthetic',generation,g.final,end,withdraw=withdraw)

    def stop(self):
        if not self.owner.confirmed.is_set():
            self.owner.close(self.end)
        self.assertTrue(self.owner.confirmed.is_set())
        self.assertTrue(self.port.stop.is_set())
        with self.assertRaises(ValueError):self.t.generation.check_live()

    def respond(self,steps):
        ch=self.port.channel
        remote=self.f.reply
        def answer():
            for kind,make in steps:
                head=carrier._recv(remote,16,self.end)
                magic,direction,seq,op,n=carrier._HEADER.unpack(head)
                raw=carrier._recv(remote,n,self.end)
                tag=carrier._recv(remote,32,self.end)
                self.assertEqual((magic,direction,op),(b'WBC3',1,kind))
                self.assertEqual(tag,hmac.digest(ch.keys[0],ch.digest+head+raw,'sha256'))
                self.ops.append(op)
                if make is None:
                    remote.shutdown(socket.SHUT_WR)
                    return
                data=make(raw)
                frame=carrier._HEADER.pack(magic,2,seq,op,len(data))+data
                remote.sendall(frame+hmac.digest(ch.keys[1],ch.digest+frame,'sha256'))
        pool=self.enterContext(ThreadPoolExecutor(1))
        return pool.submit(answer)

    def arm(self):
        self.drain.phase=2
        self.drain.own(self.t.handle,'G','inner',self.t.watch,(2,4))

    def test_owner_stop_in_selection_identity(self):
        self.f.launch_guard(self.stop)
        self.t.raw.launch_peer.assert_not_called()

    def test_two_distinct_scoped_early_receipts(self):
        self.stop()
        future=self.respond([(9,lambda _:b'WBCX\1'+self.port.channel.digest)])
        self.drain.finish(self.end)
        future.result()
        with self.assertRaises(ValueError):self.drain.finish(self.end)
        self.assertEqual(self.ops,[9])

    def test_wrong_batch_is_not_release(self):
        self.drain.phase=2
        self.stop()
        future=self.respond([(9,lambda _:b'WBCX\1'+self.port.channel.digest)])
        with self.assertRaises(ValueError):self.drain.finish(self.end)
        future.result()
        self.assertIsNone(self.drain.receipt)

    def test_wrong_instance_or_expiry_zero_send(self):
        self.arm()
        self.stop()
        with self.assertRaises(ValueError):
            self.drain.received_delete(object(),'G','inner',self.end)
        self.drain.until=0
        with self.assertRaises(ValueError):
            self.drain.received_delete(self.t.handle,'G','inner',self.end)
        self.f.reply.setblocking(False)
        with self.assertRaises(BlockingIOError):self.f.reply.recv(1)

    def inner(self,reply=True,tid=7):
        from workbench.peer_bridge import _frame
        self.f.wire,remote=self.f.pair()
        self.f.boundary=Mock()
        def answer():
            def receive(expected):
                n=int(carrier._recv(remote,4,self.end),16)
                self.assertEqual(carrier._recv(remote,n,self.end),expected)
            receive(b'host:tport:serial:synthetic')
            remote.sendall(b'OKAY'+struct.pack('=Q',tid))
            if tid!=7:return
            receive(b'tcp:6790')
            remote.sendall(b'OKAY')
            line,fields,body=_frame(remote,self.end)
            self.assertEqual((line,body),(b'DELETE /session/inner HTTP/1.1',b''))
            if reply:
                from workbench.peer_bridge import _encode
                remote.sendall(_encode(b'HTTP/1.1 200 OK',b'{"sessionId":"inner","value":null}'))
            else:
                remote.shutdown(socket.SHUT_WR)
        return self.enterContext(ThreadPoolExecutor(1)).submit(answer)

    def test_lost_inner_reply_fences_both_paths(self):
        self.arm()
        self.stop()
        task=self.inner(False)
        with self.assertRaises(ValueError):self.drain.cleanup_inner(self.end)
        task.result()
        with self.assertRaises(ValueError):self.drain.cleanup_inner(self.end)
        with self.assertRaises(ValueError):self.drain.claim_delete(self.t.handle,'G','inner',self.end)
        self.assertIsNone(self.drain.confirmed)
        self.assertIsNone(self.drain.correlation)

    def test_wrong_selected_transport_no_http(self):
        self.arm()
        self.stop()
        task=self.inner(tid=8)
        with self.assertRaises(ValueError):self.drain.cleanup_inner(self.end)
        task.result()
        self.assertFalse(self.drain.delete_once.locked())
        self.assertEqual(self.f.boundary.call_count,1)

    def test_retained_stop_then_matching_delete_ack_and_terminal(self):
        self.arm()
        self.stop()
        def confirm(wire):
            self.assertEqual(wire,b'WBD1'+bytes.fromhex(self.t.watch)
                             +hashlib.sha256(b'G').digest()+b'\5inner')
            out=b'INSTRUMENTATION_CODE: -1\n'
            self.f.output.sendall(struct.pack('<BI',1,len(out))+out+struct.pack('<BIB',3,1,0))
            self.f.output.shutdown(socket.SHUT_WR)
            return b'WBA2'+hashlib.sha256(wire).digest()
        future=self.respond([(7,confirm),(8,lambda _:struct.pack('!7Q',*range(1,8))),
                             (9,lambda _:b'WBCX\3'+self.port.channel.digest)])
        task=self.inner()
        self.drain.cleanup_inner(self.end)
        task.result()
        self.assertEqual(self.drain.correlation['dead'],7)
        self.drain.finish(self.end)
        future.result()
        self.assertEqual(self.ops,[7,8,9])
        self.assertFalse(self.t.terminal)

    @defer_runner
    def test_launch_to_close_original_readers(self):
        self.lifecycle(False)

    @defer_runner
    def test_raw_roles_join_at_terminal(self):
        self.lifecycle(True)

    test_raw_roles_join_at_terminal.use_raw=True

    @defer_runner
    def test_withdrawn_raw_observes_final_idle_without_releasing(self):
        self.lifecycle(True,withdraw=True)

    test_withdrawn_raw_observes_final_idle_without_releasing.use_raw=True

    def lifecycle(self,raw,withdraw=False):
        t,p,f=self.t,self.port,self.f
        f.wire,f.boundary=f.runner,Mock()
        p.raw.end=self.end
        p.channel.count=5
        p.write=lambda target,data,end:p.send(target,data,end,f.boundary)
        t.watch='a'*64
        self.drain.phase=2
        ids=(b'10001',b'10002')
        if raw:
            t.raw.baseline((*ids,b'10003'),self.end)
            t.reads=2
            with self.assertRaises(ValueError):t.raw.sample(ids[::-1],False,self.end)
            t.raw.sample(ids,False,self.end)
        launch=[]
        def status(name):
            data=b'INSTRUMENTATION_STATUS: workbench_'+name+b'='+launch[0].hex().encode()+b'\n'
            f.output.sendall(struct.pack('<BI',1,len(data))+data)
        def shell():
            take=lambda n:carrier._recv(f.output,n,self.end)
            self.assertEqual(take(int(take(4),16)),b'host:tport:serial:synthetic')
            f.output.sendall(b'OKAY'+struct.pack('=Q',7))
            command=take(int(take(4),16))
            self.assertTrue(command.startswith(b'shell,v2,raw:am instrument --user 0 -w -r '))
            self.assertIn(launch[0].hex().encode(),command)
            f.output.sendall(b'OKAY')
            status(b'http_bound')
        def register(nonce):
            launch.append(nonce)
            return struct.pack('!Q',50000000000)
        def created(data):
            self.assertEqual(data,bytes.fromhex(p.peer.generation)+b'inner')
            return struct.pack('!QQ',2,4)
        def confirm(data):
            status(b'delete_received')
            out=b'INSTRUMENTATION_CODE: -1\n'
            f.output.sendall(struct.pack('<BI',1,len(out))+out+struct.pack('<BIB',3,1,0))
            f.output.shutdown(socket.SHUT_WR)
            return b'WBA2'+hashlib.sha256(data).digest()
        future=self.respond([(5,register),(6,created),(7,confirm),
            (8,lambda _:struct.pack('!7Q',*range(1,8))),(9,lambda _:b'WBCX\3'+p.channel.digest)])
        reader=self.enterContext(ThreadPoolExecutor(1)).submit(shell)
        p.peer=carrier.RunnerInstance(p,self.end)
        if raw:
            args=(f.f.ep,7,t.key,self.end)
            with t._evidence(self.end):
                self.assertIs(t.launch_peer(*args),p.peer)
            self.assertIs(t.peer_instance(*args)[0],p.peer)
        else:
            with t._evidence(self.end):
                t.handle=p.peer.launch(self.end)
            p.peer.accept(self.end)
            with t._evidence(self.end):
                t.bootstrap.retain('runner',p.peer.stream,self.end)
            t.bootstrap.start_drain()
            t.peer_generation=p.peer.generation
        reader.result()
        self.assertTrue(p.peer.ready.wait(1))
        p.peer.created('inner',self.end)
        if raw:
            self.assertEqual(len(t.observe_android('started',self.end)['events']),6)
        if raw and not withdraw:
            claim=(p.peer,p.peer.generation,'inner',self.end)
            self.drain.claim_delete(*claim)
            self.drain.confirm_response(*claim)
            t.confirm_peer_delete(*claim)
            t.observe_peer_exit(self.end)
            with self.assertRaises(ValueError):t.raw.observe_android('terminal',self.end)
            with self.assertRaises(ValueError):t.raw.sample(ids[::-1],True,self.end)
            t.raw.sample(ids,True,self.end)
            events=t.observe_android('terminal',self.end)['events']
            self.assertEqual([e[0] for e in events[-4:]],['instrumentation_finished',
                'terminal_idle','server_exited','terminal_idle'])
            self.assertEqual(t.session,'inner')
            self.assertTrue(p.close(self.end))
        else:
            t.session='inner'
            self.stop()
            task=self.inner()
            if withdraw:
                from workbench.peer_bridge import role_query
                from workbench.helper_terminal import HELPERS
                wire,remote=f.pair()
                def sample():
                    take=lambda n:carrier._recv(remote,n,self.end)
                    self.assertEqual(take(int(take(4),16)),b'host:tport:serial:synthetic')
                    remote.sendall(b'OKAY'+struct.pack('=Q',7))
                    self.assertEqual(take(int(take(4),16)),role_query(False).encode())
                    body=b''.join(pkg.encode()+b' '+uid+b' 20 (NONEXISTENT)\n'
                                  for pkg,uid in zip(HELPERS,ids))
                    remote.sendall(b'OKAY'+struct.pack('<BI',1,len(body))+body+struct.pack('<BIB',3,1,0))
                    remote.shutdown(socket.SHUT_WR)
                idle=self.enterContext(ThreadPoolExecutor(1)).submit(sample)
                f.boundary.side_effect=lambda:setattr(f,'wire',wire) if f.boundary.call_count==4 else None
            self.assertTrue(p.close(self.end))
            if withdraw:
                idle.result()
                self.assertEqual(self.drain.cleanup_idle,ids)
                self.assertEqual(len(t.raw.samples),2)
                self.assertTrue(p.stop.is_set())
            task.result()
        future.result()
        self.assertEqual(self.ops,[5,6,7,8,9])
        self.assertTrue(t.bootstrap.result)
        self.assertEqual(self.drain.correlation['dead'],7)
        self.assertEqual(t.terminal,raw and not withdraw)

    def test_unknown_never_replays(self):
        self.arm()
        self.stop()
        self.drain.claim_delete(self.t.handle,'G','inner',self.end)
        self.drain.confirm_response(self.t.handle,'G','inner',self.end)
        future=self.respond([(7,None)])
        for _ in range(2):
            with self.assertRaises((OSError,ValueError)):
                self.drain.received_delete(self.t.handle,'G','inner',self.end)
        future.result()
        self.assertEqual(self.ops,[7])
        self.assertIsNone(self.drain.correlation)
