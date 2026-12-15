"""Owner-only denial ledger. Never a source of identity or permission."""
from contextlib import closing, contextmanager
import os
from pathlib import Path
import sqlite3
import stat
import time

from .station_deployment import _sha, _budget


def _require(ok):
    if not ok:
        raise ValueError('custody_journal_unconfirmed')


_SCHEMA = """CREATE TABLE attempts (
    lease TEXT PRIMARY KEY NOT NULL, intent TEXT NOT NULL,
    stage TEXT NOT NULL, proof TEXT
) WITHOUT ROWID"""


def _private(path, directory=False):
    info = path.lstat()
    _require(path.is_absolute() and path.resolve(strict=True)==path
             and info.st_uid==os.geteuid()
             and (info.st_mode==(stat.S_IFDIR|0o700) if directory else
                  info.st_mode==(stat.S_IFREG|0o600) and info.st_nlink==1))
    return info


def initialize(path):
    """Owner provisioning only. Never reset, migrate or replace a journal."""
    path = Path(path)
    _private(path.parent,True)
    os.close(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600))
    with closing(sqlite3.connect(path.as_uri()+'?mode=rw',uri=True)) as db:
        db.execute('PRAGMA fullfsync=ON')
        db.execute('PRAGMA synchronous=EXTRA')
        db.execute(_SCHEMA)


class Journal:
    def __init__(self,path):
        self.path = Path(path)
        self.directory = _private(self.path.parent,True)
        self.file = _private(self.path)

    def _current(self,end):
        _require(os.path.samestat(self.directory,_private(self.path.parent,True))
                 and os.path.samestat(self.file,_private(self.path)))
        _budget(end)

    def preflight(self,end):
        with self._transaction(end):
            pass

    @contextmanager
    def _transaction(self,end):
        self._current(end)
        with closing(sqlite3.connect(self.path.as_uri()+'?mode=rw',uri=True,
                                     timeout=_budget(end,cap=.01),isolation_level=None)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA fullfsync=ON')
            while True:
                self._current(end)
                try:
                    # SQLite may take the schema lock while configuring
                    # durability, before BEGIN. Never retry a transaction.
                    db.execute('PRAGMA synchronous=EXTRA')
                    _require(db.execute('PRAGMA synchronous').fetchone()==(3,))
                    self._current(end)
                    db.execute('BEGIN IMMEDIATE')
                    break
                except sqlite3.OperationalError as exc:
                    if db.in_transaction or getattr(exc,'sqlite_errorcode',None)!=sqlite3.SQLITE_BUSY:
                        raise
                    time.sleep(_budget(end,cap=.002))
            self._current(end)
            _require(db.execute('PRAGMA journal_mode').fetchone()==('delete',))
            _require(db.execute('SELECT sql FROM sqlite_master').fetchall()==[(_SCHEMA,)])
            yield db
            self._current(end)
            db.execute('COMMIT')
            self._current(end)

    def start(self,op,lease,body,proof,end,*,guard=None):
        # The key is the verified lease, not the nonce: a new intent cannot
        # reserve the same lease a second time. The body includes its resource.
        key, intent = _sha(lease.encode('ascii')), _sha(body)
        with self._transaction(end) as db:
            row = db.execute('SELECT intent,stage,proof FROM attempts WHERE lease=?',(key,)).fetchone()
            if guard is not None:
                guard()
            if op==0:
                _require(row is None)
                db.execute("INSERT INTO attempts VALUES (?,?,'reserving',NULL)",(key,intent))
            elif op==1:
                _require(row==(intent,'reserved',_sha(proof)))
                db.execute("UPDATE attempts SET stage='consuming' WHERE lease=?",(key,))
            else:
                _require(op==2)
                if row is None:
                    db.execute("INSERT INTO attempts VALUES (?,?,'stopping',NULL)",(key,intent))
                else:
                    _require(row[0]==intent and row[1] in
                             ('reserving','reserving-committed','reserved',
                              'consuming','consuming-committed','consumed'))
                    db.execute("UPDATE attempts SET stage='stopping',proof=NULL WHERE lease=?",(key,))
        return key,intent

    def dispatch(self,op,claim,end,*,guard=None):
        # Recheck after lease I/O, including a stop from a different process.
        # This transition is the one irrevocable issuer submission point.
        with self._transaction(end) as db:
            stage = ('reserving','consuming','stopping')[op]
            if guard is not None:
                guard()
            result = db.execute('UPDATE attempts SET stage=? '
                                'WHERE lease=? AND intent=? AND stage=?',
                                (stage+'-committed',*claim,stage))
            _require(result.rowcount==1)

    def complete(self,op,claim,reply,end,*,guard=None):
        # Called only after independent reply verification. No rollback to
        # an eligible state on loss, cancellation or interrupted delivery.
        pending, final = (('reserving','reserved'),('consuming','consumed'),
                          ('stopping','stopped'))[op]
        with self._transaction(end) as db:
            if guard is not None:
                guard()
            result = db.execute('UPDATE attempts SET stage=?,proof=? '
                                'WHERE lease=? AND intent=? AND stage=?',
                                (final,_sha(reply) if op==0 else None,*claim,pending+'-committed'))
            _require(result.rowcount==1)

    @contextmanager
    def delivery(self,op,claim,end):
        # Serialize a single nonblocking send with cancellation by a second
        # owner process. Never hold this transaction over an issuer call.
        with self._transaction(end) as db:
            row = db.execute('SELECT stage FROM attempts WHERE lease=? AND intent=?',claim).fetchone()
            _require(row==(('reserved','consumed','stopped')[op],))
            self._current(end)
            yield
