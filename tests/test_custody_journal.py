"""Local state only. Opaque labels below are not authority or signatures."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import platform
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

from workbench.custody_journal import Journal, initialize
from workbench.custody_receiver import _Attempt
from workbench.custody_service import run_owner


ROOT = Path(__file__).resolve().parents[1]


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = self.root/'ledger'
        initialize(self.path)
        self.j = Journal(self.path)
        self.end = time.monotonic()+10

    def begin(self,op,owner=None):
        j = owner or self.j
        claim = j.start(op,'lease',b'intent',b'opaque' if op==1 else None,self.end)
        j.dispatch(op,claim,self.end)
        return claim

    def complete(self,op):
        claim = self.begin(op)
        self.j.complete(op,claim,b'opaque',self.end)
        with self.j.delivery(op,claim,self.end):
            pass
        return claim

    def test_same_lease_and_intent_once(self):
        self.j.preflight(self.end)
        claim = self.complete(0)
        for op,body,proof in [(0,b'another',None),(1,b'intent',b'other'),(2,b'other',None)]:
            with self.assertRaises(ValueError):
                self.j.start(op,'lease',body,proof,self.end)
        self.assertEqual(self.complete(1),claim)
        with self.assertRaises(ValueError):
            self.begin(1,Journal(self.path))
        self.complete(2)
        for op in (0,1,2):
            with self.assertRaises(ValueError):
                self.begin(op,Journal(self.path))
        self.assertNotIn(b'opaque',self.path.read_bytes())

    def test_cancel_before_dispatch_and_during_redemption(self):
        self.complete(0)
        claim = self.begin(1)
        other = Journal(self.path)
        cancel = self.begin(2,other)
        with self.assertRaises(ValueError):
            self.j.complete(1,claim,b'late',self.end)
        other.complete(2,cancel,b'fenced',self.end)
        with self.assertRaises(ValueError):
            self.begin(0)
        claim = self.j.start(0,'another',b'next',None,self.end)
        other.start(2,'another',b'next',None,self.end)
        with self.assertRaises(ValueError):
            self.j.dispatch(0,claim,self.end)

    def test_restart_after_interruption(self):
        command = """from workbench.custody_journal import Journal
import time,sys,os
j=Journal(sys.argv[1])
e=time.monotonic()+3
c=j.start(0,'lease',b'intent',None,e)
j.dispatch(0,c,e)
os._exit(17)
"""
        result = subprocess.run([sys.executable,'-c',command,self.path],cwd=ROOT,timeout=6)
        self.assertEqual(result.returncode,17)
        for op in (0,1):
            with self.assertRaises(ValueError):
                self.begin(op)
        self.complete(2)

    def test_concurrent_consumption(self):
        self.complete(0)
        def consume(_):
            try:
                self.begin(1,Journal(self.path))
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(consume,range(2))),1)

    def test_busy_before_begin_only(self):
        from unittest.mock import patch
        connect=sqlite3.connect
        calls=[]
        class FirstBusy(sqlite3.Connection):
            def execute(self,sql,*args):
                calls.append(sql)
                if sql=='PRAGMA synchronous=EXTRA' and calls.count(sql)==1:
                    conflict=sqlite3.OperationalError('database is locked')
                    conflict.sqlite_errorcode=sqlite3.SQLITE_BUSY
                    raise conflict
                return super().execute(sql,*args)
        with patch.object(sqlite3,'connect',lambda *a,**kw:connect(*a,factory=FirstBusy,**kw)):
            self.j.start(0,'lease',b'intent',None,self.end)
        self.assertEqual(calls.count('PRAGMA synchronous=EXTRA'),2)
        self.assertEqual(calls.count('BEGIN IMMEDIATE'),1)
        self.assertEqual(calls.count('COMMIT'),1)

    def test_reservation_response_interrupted_before_publication(self):
        claim = self.begin(0)
        self.j.complete(0,claim,b'opaque',self.end)
        with self.assertRaises(KeyboardInterrupt):
            with self.j.delivery(0,claim,self.end):
                raise KeyboardInterrupt()
        restarted = Journal(self.path)
        with self.assertRaises(ValueError):
            self.begin(0,restarted)
        with self.assertRaises(ValueError):
            _Attempt().begin(1,object(),b'opaque')
        self.begin(2,restarted)
        with self.assertRaises(ValueError):
            self.begin(1)

    def test_cancel_first_stays_fenced(self):
        self.complete(2)
        with self.assertRaises(ValueError):
            self.begin(0,Journal(self.path))

    def test_busy_storage_spends_no_dispatch(self):
        db = sqlite3.connect(self.path)
        try:
            db.execute("BEGIN IMMEDIATE")
            with self.assertRaises((ValueError,sqlite3.OperationalError)):
                self.j.start(0,'lease',b'intent',None,time.monotonic()+.035)
            self.assertEqual(db.execute("SELECT count(*) FROM attempts").fetchone(),(0,))
        finally:
            db.close()
        self.complete(0)

    def test_stop_after_commit_before_reply(self):
        self.complete(0)
        claim = self.begin(1)
        self.j.complete(1,claim,b'opaque',self.end)
        self.begin(2,Journal(self.path))
        with self.assertRaises(ValueError):
            with self.j.delivery(1,claim,self.end):
                self.fail('late delivery')
        with self.assertRaises(ValueError):
            self.begin(2)

    def test_lost_reply_and_no_process_resume(self):
        self.complete(0)
        claim = self.begin(1)
        self.j.complete(1,claim,b'opaque',self.end)
        local,peer = socket.socketpair()
        peer.close()
        with local,self.assertRaises(OSError):
            with self.j.delivery(1,claim,self.end):
                local.send(b'result')
        with self.assertRaises(ValueError):
            self.begin(1,Journal(self.path))
        with self.assertRaises(ValueError):
            _Attempt().begin(1,object(),b'opaque')
        self.complete(2)

    def test_unavailable_journal_and_deadline(self):
        with self.assertRaises(FileExistsError):
            initialize(self.path)
        with self.assertRaises(FileNotFoundError):
            Journal(self.root/'missing')
        with self.assertRaises(ValueError):
            self.j.start(0,'lease',b'intent',None,time.monotonic())
        path = self.root/'new'
        initialize(path)
        os.replace(path,self.path)
        with self.assertRaises(ValueError):
            self.j.preflight(self.end)

    def test_public_entry_no_listener(self):
        with self.assertRaisesRegex(ValueError,'custody_service_not_enrolled'):
            run_owner(None,lambda:self.fail('unexpected socket activation'),self.end)

    @unittest.skipUnless(sys.platform=='darwin' and platform.machine()=='arm64'
                         and sys.version_info[:2]==(3,12),'Mac arm64')
    def test_native_entry(self):
        out = self.root/'build'
        subprocess.run([sys.executable,'-I','-S',ROOT/'scripts/build_custody_service.py',out],
                       check=True,capture_output=True,timeout=60)
        result = subprocess.run([out/'check-custody-service','--check-owner'],
                                cwd='/',env={},capture_output=True,timeout=8)
        self.assertEqual((result.returncode,result.stderr.strip()),(2,b'custody_service_not_enrolled'))
