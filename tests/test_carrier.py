from contextlib import contextmanager
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path

from workbench import carrier
try:
    from workbench._mac_attended import _channel_key
except ImportError:
    _channel_key = None


@unittest.skipUnless(_channel_key, 'Security.framework native extension')
class CrossLanguage(unittest.TestCase):
    def test_actual_ecdh_and_frames(self):
        base = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(['javac','--release','8','-d',tmp,
                            base/'adapters/android/observer/Carrier.java',
                            base/'tests/CarrierCase.java'],check=True)
            for case in ('healthy','direction','type','sequence','tag','replay','expired','response'):
                with self.subTest(case=case), self.channel(tmp) as pair:
                    sock, proc = pair
                    end = carrier.time.monotonic()+4
                    offer = carrier.Offer(bytes(32),bytes(32),2,bytes(32))
                    sock.sendall(offer.hello)
                    response = carrier._recv(sock,97,end)
                    if case=='response':
                        response = bytes([response[0]^1])+response[1:]
                    chan=carrier.Channel(sock,offer,response,end)
                    with self.assertRaises(ValueError):
                        offer.exchange(response)
                    log=[]
                    def write(stream,wire,limit):
                        if log and case=='replay':
                            wire=log[0]
                        elif log and case in ('direction','type','sequence','tag'):
                            pos={'direction':4,'type':13,'sequence':12,'tag':17}[case]
                            wire=wire[:pos]+bytes([wire[pos]^1])+wire[pos+1:]
                        log.append(wire)
                        self.assertEqual(stream.send(wire),len(wire))
                    def exchange():
                        self.assertEqual(chan.call(0,b'',end,write),b'')
                        return chan.call(1,b'data',0 if case=='expired' else end,write)
                    if case=='healthy':
                        self.assertEqual(exchange(),b'data')
                    else:
                        with self.assertRaises((ValueError,OSError,EOFError)):
                            exchange()
                        self.assertTrue(chan.lost.is_set())
                        self.assertEqual(len(log),1 if case in ('expired','response') else 2)
                    sock.close()
                    self.assertEqual(proc.wait(timeout=3),0 if case=='healthy' else 8)

    @contextmanager
    def channel(self,tmp):
        a,b=socket.socketpair()
        with a,b,subprocess.Popen(['java','-cp',tmp,'workbench.runner.CarrierCase'],
                                  stdin=b,stdout=b) as child:
            b.close()
            try:
                yield a,child
            finally:
                a.close()


class DrainTests(unittest.TestCase):
    def test_public_record_and_distinct_final(self):
        import struct
        import hashlib
        for fault in ('healthy','duplicate','stderr','short','exit'):
            a,b=socket.socketpair()
            with a,b,self.subTest(fault=fault):
                drain=carrier.StatusDrain(a,carrier.time.monotonic()+2)
                def emit(kind,data):
                    b.sendall(struct.pack('<BI',kind,len(data))+data)
                record=b'INSTRUMENTATION_STATUS: workbench_carrier='+b'ce'*97+b'\n'
                trailer=b'INSTRUMENTATION_STATUS_CODE: 1\nINSTRUMENTATION_CODE: -1\n'
                emit(1,record[:17])
                emit(1,record[17:])
                self.assertTrue(drain.ready.wait(1))
                self.assertEqual(drain.response,b'\xce'*97)
                self.assertFalse(drain.done.is_set())
                if fault=='stderr':emit(2,b'bad')
                emit(1,(record if fault=='duplicate' else b'')+trailer)
                if fault!='short':emit(3,bytes([int(fault=='exit')]))
                b.shutdown(socket.SHUT_WR)
                self.assertTrue(drain.done.wait(1))
                self.assertEqual(drain.result,hashlib.sha256(record+trailer).digest()
                                 if fault=='healthy' else None)
