"""Attempt-local driver copy. Cleanup is outside provider and lease lifetimes."""
import json
import os
from pathlib import Path
import secrets
import stat
import threading
import time


class ScratchChanged(ValueError):
    pass


def _require(ok):
    if not ok:
        raise ScratchChanged('reader_scratch_changed')


def _identity(info):
    # Removing children changes directory timestamps during our own walk.
    return (info.st_dev,info.st_ino,stat.S_IFMT(info.st_mode),
            None if stat.S_ISDIR(info.st_mode) else info.st_ctime_ns)


def _at(fd,name):
    return _identity(os.stat(name,dir_fd=fd,follow_symlinks=False))


class ReaderScratch:
    """No pathname-based finalizer, no discovery or adoption of old directories."""
    budget=1.0

    def __init__(self,root):
        self.root=Path(root)
        self.parent=self.fd=None
        self.inventory=None
        self.stop=threading.Event()
        self.failure=None
        self.state=None

    def __enter__(self):
        return self

    def create(self):
        _require(self.parent is None)
        self.flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW
        self.parent=os.open(self.root,self.flags)
        info=os.fstat(self.parent)
        _require(info.st_uid==os.getuid() and not info.st_mode&0o077)
        self.name='reader-'+secrets.token_hex(16)
        os.mkdir(self.name,0o700,dir_fd=self.parent)
        self.fd=os.open(self.name,self.flags,dir_fd=self.parent)
        self.identity=_identity(os.fstat(self.fd))
        self.marker=self.name+'.pending'
        mark=os.open(self.marker,os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_WRONLY,
                     0o600,dir_fd=self.parent)
        with os.fdopen(mark,'w') as stream:
            json.dump(dict(schema='reader-scratch/1',name=self.name,identity=self.identity),stream)
            stream.flush()
            os.fsync(mark)
            self.token=_identity(os.fstat(mark))
        os.fsync(self.parent)
        return (self.root/self.name).resolve()/'reader'

    def seal(self):
        # Snapshot before exposing the verified derivative. Never adopt entries
        # found later or follow its dependency symlink into the installation.
        _require(self.inventory is None and os.listdir(self.fd)==['reader'])
        entries={}
        def failed(exc):raise exc
        for path,dirs,files,fd in os.fwalk('.',dir_fd=self.fd,onerror=failed):
            for name in dirs+files:
                item=_at(fd,name)
                _require(item[0]==self.identity[0])
                entries[path,name]=item
        self.inventory=entries

    def _check(self):
        if self.stop.is_set() or time.monotonic()>=self.end:
            raise TimeoutError()
        _require(self.identity==_at(self.parent,self.name) and self.token==_at(self.parent,self.marker))

    def _empty(self,fd,path):
        for name in os.listdir(fd):
            self._check()
            expected=self.inventory.get((path,name))
            _require(expected==_at(fd,name))
            if stat.S_ISDIR(expected[2]):
                child=os.open(name,self.flags,dir_fd=fd)
                try:
                    _require(_identity(os.fstat(child))==expected)
                    self._empty(child,os.path.join(path,name))
                finally:
                    os.close(child)
                self._check()
                _require(expected==_at(fd,name))
                os.rmdir(name,dir_fd=fd)
            else:
                os.unlink(name,dir_fd=fd)

    def _dispose(self):
        try:
            self._check()
            if self.inventory is None:
                _require(not os.listdir(self.fd))
            else:
                self._empty(self.fd,'.')
            self._check()
            os.rmdir(self.name,dir_fd=self.parent)
            os.fsync(self.parent)
            _require(self.token==_at(self.parent,self.marker))
            os.unlink(self.marker,dir_fd=self.parent)
            os.fsync(self.parent)
        except BaseException as exc:
            self.failure=type(exc).__name__
        finally:
            self._close()

    def _close(self):
        for descriptor in (self.fd,self.parent):
            if descriptor is not None:
                try:
                    os.close(descriptor)
                except OSError as exc:
                    self.failure=self.failure or type(exc).__name__

    def __exit__(self,kind,first,tb):
        if self.fd is None:
            self._close()
            return
        worker=threading.Thread(target=self._dispose,daemon=True)
        self.end=time.monotonic()+self.budget
        try:
            worker.start()
            worker.join(max(0,self.end-time.monotonic()))
            if worker.is_alive():
                self.stop.set()
                failure='TimeoutError'
            else:
                failure=self.failure
        except BaseException as exc:
            self.stop.set()
            if isinstance(exc,RuntimeError) and worker.ident is None:
                self._close()
            failure=type(exc).__name__
        if failure:
            reason='reader_cleanup_pending' if failure=='TimeoutError' else 'reader_cleanup_failed'
            error=first if first is not None else ValueError(reason)
            error.driver_cleanup_errors=getattr(error,'driver_cleanup_errors',[])+[
                dict(phase='reader_cleanup',type=failure,reason=reason)]
            if first is None:
                clean=bool(self.state and self.state.get('clean'))
                error.driver_cleanup_status=dict(clean=clean,quarantined=not clean)
                raise error from None
