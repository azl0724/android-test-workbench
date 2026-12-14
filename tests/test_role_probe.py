"""Synthetic framing only: no Android process, trust source or live service."""
from contextlib import ExitStack,contextmanager
import os
import socket
import struct
import time
from unittest.mock import Mock
import unittest
from workbench import carrier
from workbench.peer_bridge import role_read,role_query,_OBSERVER
from workbench.helper_terminal import HELPERS
from workbench.station_exchange import _BoundReservation
from workbench.station_deployment import _Reservation
from workbench.station_runtime import IssuedTicket
import test_station_selection
import test_boot_identity


class RoleTests(unittest.TestCase):
    def pair(self):
        return tuple(self.enterContext(s) for s in socket.socketpair())

    def test_os_answers(self):
        def read(packages,ids,states):
            lines=''.join(f'{p} {i} {v}\n' for p,i,v in zip(packages,ids,states)).encode()
            a,b=self.pair()
            b.sendall(struct.pack('<BI',1,len(lines))+lines+struct.pack('<BIB',3,1,0))
            b.shutdown(socket.SHUT_WR)
            return role_read(a,time.monotonic()+1,True)
        roles=(*HELPERS,_OBSERVER)
        ids=(10001,10002,10003)
        states=['20 (NONEXISTENT)']*3
        self.assertEqual(read(roles,ids,states),tuple(str(i).encode() for i in ids))
        for bad in [(roles,ids[:2],states),(roles[::-1],ids,states),
                    (roles,(10001,10002,10001),states),(roles,ids,['2 (TOP)',*states[1:]])]:
            with self.assertRaises(ValueError):read(*bad)
        for initial in (True,False):
            query=role_query(initial)
            self.assertIn('--no-test-api-access',query)
            self.assertIn('am get-uid-state',query)
            self.assertNotIn('force-stop',query)
            self.assertEqual(_OBSERVER in query,initial)

    def test_immediate_failure_no_eof(self):
        for kind,marker in [(2,b'warning'),(1,b'INSTRUMENTATION_ABORTED: error'),
                            (1,b'INSTRUMENTATION_FAILED: error'),(1,b'shortMsg=error')]:
            a,b=self.pair()
            reader=carrier.StatusDrain(a,time.monotonic()+2)
            record=b'INSTRUMENTATION_STATUS: workbench_carrier='+b'ce'*97+b'\n'
            b.sendall(struct.pack('<BI',1,len(record))+record)
            self.assertTrue(reader.ready.wait(1))
            b.sendall(struct.pack('<BI',kind,len(marker))+marker)
            self.assertTrue(reader.done.wait(.5))
            with self.assertRaises(ValueError):reader.check()
            self.assertIsNone(reader.result)

    def test_final_fences_before_eof(self):
        for exit_frame in (b'',struct.pack('<BIB',3,1,0)):
            a,b=self.pair()
            reader=carrier.StatusDrain(a,time.monotonic()+2)
            record=b'INSTRUMENTATION_STATUS: workbench_carrier='+b'ce'*97+b'\n'
            b.sendall(struct.pack('<BI',1,len(record))+record)
            self.assertTrue(reader.ready.wait(1))
            reader.check()
            code=b'INSTRUMENTATION_CODE: -1\n'
            b.sendall(struct.pack('<BI',1,len(code))+code+exit_frame)
            self.assertTrue(reader.ended.wait(.5))
            self.assertFalse(reader.done.is_set())
            with self.assertRaises(ValueError):reader.check()
            if not exit_frame:b.sendall(struct.pack('<BIB',3,1,0))
            b.shutdown(socket.SHUT_WR)
            self.assertTrue(reader.done.wait(1))
            self.assertIsNotNone(reader.result)

    def test_acquisition_deadline_and_unwind(self):
        for failure in ('expired','wrong_tid','attach'):
            held,_=self.pair()
            a,b=self.pair()
            b.sendall(b'OKAY'+struct.pack('=Q',8 if failure=='wrong_tid' else 7)+b'FAIL')
            limits=[]
            @contextmanager
            def measurement(h,limit):
                limits.append(limit)
                with a:yield a,lambda:None
            ep=Mock(measurement=measurement)
            def emit(sock,frame,limit,final):
                # Queued, deterministic tport and service replies.
                sock.sendall(frame)
            end=time.monotonic()+4
            limit=end-5 if failure=='expired' else end-2
            with ExitStack() as stack:
                with self.assertRaises(ValueError):
                    carrier.attach(stack,ep,held,7,'fixture',Mock(hello=b'a'),None,end,emit,budget=limit)
                self.assertEqual(limits,[] if failure=='expired' else [limit])
                if limits:self.assertEqual(a.fileno(),-1)

    def test_observer_lost_after_second_inventory(self):
        a,b=self.pair()
        offer=Mock()
        offer.exchange.return_value=(bytes(32),(bytes(32),bytes(32)))
        raw=_BoundReservation(Mock(),b'x',b'y',[0]*18)
        raw.end=end=time.monotonic()+2
        raw.bound=(object(),None,7)
        raw.port=Mock()
        raw.port.raw=raw.port.ticket.raw=raw
        raw.port.stop.is_set.return_value=False
        raw.port.channel=carrier.Channel(a,offer,None,end)
        raw.current(raw.bound[0],7,end)
        b.sendall(b'buffered')
        b.shutdown(socket.SHUT_WR)
        with self.assertRaises(ValueError):raw.current(raw.bound[0],7,end)
        self.assertEqual(a.recv(8),b'buffered')

    def test_expired_child_does_not_spend_close(self):
        f=test_station_selection.SelectionTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        t=f.ticket
        t.observer_pending=True
        t._retire_observer=Mock()
        with self.assertRaises(ValueError):t.close_pending(time.monotonic()-1)
        self.assertFalse(t.observer_close.locked())
        t.close_pending(f.end)
        t._retire_observer.assert_called_once()

    def test_bound_ticket_release_waits_for_cancel(self):
        for ack in (True,False):
            f=test_station_selection.SelectionTests()
            f.setUp()
            self.addCleanup(f.doCleanups)
            g=test_boot_identity.BootTests()
            g.setUp()
            self.addCleanup(g.doCleanups)
            g.activate()
            f.end=int(f.end*1e9)/1e9
            state=_Reservation()
            plan=Mock(pid=os.getpid(),reservation=state,final=g.final)
            state.owner,state.key=plan,f.key
            plan.issued.locked.return_value=True
            body=b'synthetic'
            raw=_BoundReservation(plan,body,b'', [0]*13+[f.key,0,0,int(f.end*1e9)+1])
            with self.assertRaises(ValueError):raw.ready(f.end)
            a,b=self.pair()
            a.sendall(g.boot.register(a,body,f.end))
            from workbench.owner_activation import retain
            raw.boot,raw.attest=retain(b,body,raw.generation,g.final,f.end,withdraw=raw.withdraw)
            t=f.ticket=IssuedTicket(raw,f.key,f.lease.key,int(f.end*1e9),f.ticket.identity,
                                     activation=b'fixture',original=raw.generation)
            self.assertTrue(t.ready(f.end))
            with f.select():
                self.assertTrue(t.bind(f.ep,f.sock,7,f.end))
                self.assertTrue(t.unbind(f.end))
            def cancel(resource,key,end):
                g.boot.close(end)
                state.cancellation=Mock(local=True,confirmed=ack)
                return ack
            plan.revoke_reservation.side_effect=cancel
            if ack:self.assertTrue(t.release(f.end))
            else:
                with self.assertRaises(ValueError):t.release(f.end)
                self.assertEqual(t.phase,'unconfirmed')
            self.assertTrue(g.boot.confirmed.is_set())
            with self.assertRaises(ValueError):t.release(f.end)
            plan.revoke_reservation.assert_called_once()


class Android14ScriptTests(unittest.TestCase):
    def test_full_fixed_script(self):
        import subprocess
        # Shell builtins substitute every Android command. No device or server.
        commands = r"""
pidof() { return 1; }
am() {
    case "$1" in
        get-current-user) echo 0;;
        get-uid-state) if [ "$CASE" = busy ]; then echo '2 (TOP)'; else echo '20 (NONEXISTENT)'; fi;;
        help) if [ "$CASE" = unsupported ]; then echo absent; else echo --no-test-api-access; fi;;
        *) return 1;;
    esac
}
pm() {
    if [ "$2" = instrumentation ]; then
        echo 'instrumentation:io.appium.uiautomator2.server.test/androidx.test.runner.AndroidJUnitRunner (target=io.appium.uiautomator2.server)'
    elif [ "$3" = -U ]; then
        case "$6" in
            io.appium.uiautomator2.server) uid=10001;;
            io.appium.uiautomator2.server.test) uid=10002;;
            workbench.diagnostics.observer) uid=10003;;
            io.appium.settings) uid=10004;;
            *) return 1;;
        esac
        echo "package:$6 uid:$uid"
        if [ "$CASE" = pm_failed ]; then return 9; fi
        if [ "$6" = io.appium.uiautomator2.server ]; then
            echo "package:io.appium.uiautomator2.server.test uid:10002"
        fi
        if [ "$CASE" = duplicate ]; then echo "package:$6 uid:$uid"; fi
    elif [ "$5" = --uid ]; then
        case "$6" in
            10001) name=io.appium.uiautomator2.server;;
            10002) name=io.appium.uiautomator2.server.test;;
            10003) name=workbench.diagnostics.observer;;
            10004) name=io.appium.settings;;
            *) return 1;;
        esac
        case "$CASE" in
            extra) echo "package:$name uid:$6"; echo;;
            bare) echo "package:$name";;
            wrong) echo "package:$name uid:10009";;
            foreign) echo "package:other uid:$6";;
            shared) echo "package:$name uid:$6"; echo "package:other uid:$6";;
            *) echo "package:$name uid:$6";;
        esac
    else return 1; fi
}
"""
        from scripts.review_current_baseline import QUERY, ROLES
        for initial in (True,False,None):
            for case,code in [('healthy',0),('pm_failed',56),('bare',60),('wrong',60),('foreign',60),
                              ('shared',60),('extra',60),('duplicate',58),('busy',62),('unsupported',65)]:
                if initial is None and case=='unsupported':continue  # no instrumentation
                with self.subTest(initial=initial,case=case):
                    query=QUERY.decode('ascii') if initial is None else role_query(initial)
                    script=commands+query.removeprefix('shell,v2,raw:')
                    proc=subprocess.run(['/bin/sh'],input=script,text=True,capture_output=True,
                                        timeout=3,env={'PATH':'/usr/bin:/bin','CASE':case})
                    self.assertEqual(proc.returncode,code,proc.stderr)
                    if not code:
                        roles=(*HELPERS,_OBSERVER) if initial else HELPERS
                        if initial is None:
                            roles=ROLES
                            expected=[10001,10002,10004,10003]
                        else:
                            expected=range(10001,10001+len(roles))
                        self.assertEqual(proc.stdout.splitlines(),[
                            f'{role} {uid} 20 (NONEXISTENT)' for uid,role in zip(expected,roles,strict=True)])
