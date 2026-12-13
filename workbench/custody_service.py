"""Single-attempt service embedded by the independent resource owner."""
import math
import os
import select
import socket
import stat
import threading
import time

from .custody_receiver import Receiver, _CLIENTS
from .station_deployment import _RELEASE_POLICY


# Private service build input: approved policy -> already owned socket path.
# Never bind, unlink, discover, or take ownership of the host's listener.
_LISTENERS = {}
_once = threading.Lock()


def _require(ok):
    if not ok:
        raise ValueError('custody_service_unconfirmed')


def _listener(listener, path):
    _require(type(listener) is socket.socket and listener.family==socket.AF_UNIX
             and listener.type==socket.SOCK_STREAM and not listener.getblocking()
             and listener.getsockopt(socket.SOL_SOCKET,socket.SO_ACCEPTCONN)==1
             and type(path) is str and os.path.isabs(path) and listener.getsockname()==path)
    directory = os.lstat(os.path.dirname(path))
    info = os.lstat(path)
    _require(stat.S_ISDIR(directory.st_mode) and not directory.st_mode & 0o077
             and stat.S_ISSOCK(info.st_mode) and info.st_nlink==1
             and directory.st_uid==info.st_uid==os.geteuid())
    return (listener.fileno(),os.fstat(listener.fileno()),directory,info)


def _serve(accept, handle, end):
    # One stream per operation. Cancellation has its own slot even when a
    # reserve/redeem response is pending. No implicit replay or new budget.
    finished = threading.Event()
    failed = threading.Event()
    workers = []

    def consume(peer):
        with peer:
            try:
                _require(time.monotonic()<end)
                op = handle(peer,end)
                _require(type(op) is int and op in (0,1,2) and time.monotonic()<end)
                if op==2:
                    finished.set()
            except BaseException:
                failed.set()

    try:
        while len(workers)<3 and not finished.is_set():
            left = end-time.monotonic()
            if left<=0:
                break
            peer = accept(min(left,0.05))
            if peer is None:
                continue
            if finished.is_set() or time.monotonic()>=end:
                peer.close()
                break
            worker = threading.Thread(target=consume,args=(peer,),daemon=True)
            try:
                worker.start()
            except BaseException:
                peer.close()
                raise
            workers.append(worker)
    finally:
        for worker in workers:
            worker.join(max(0,end-time.monotonic()))
    _require(all(not worker.is_alive() for worker in workers)
             and not failed.is_set() and finished.is_set() and time.monotonic()<end)
    # This is a service-drain result only, never Android terminal evidence.
    return True


def _prepare(issuer, end):
    if len(_RELEASE_POLICY)!=1 or len(_CLIENTS)!=1 or len(_LISTENERS)!=1:
        raise ValueError('custody_service_not_enrolled')
    policy, = _RELEASE_POLICY
    _require(policy in _CLIENTS and policy in _LISTENERS
             and type(end) is float and math.isfinite(end)
             and 0<end-time.monotonic()<=threading.TIMEOUT_MAX)
    path = _LISTENERS[policy]
    receiver = Receiver(policy,issuer)
    receiver.journal.preflight(end)
    _require(_once.acquire(blocking=False))
    return path,receiver


def run_product(hardware, take_listener, end):
    from .custody_issuer import OwnerIssuer
    if len(_RELEASE_POLICY)!=1:
        raise ValueError('custody_service_not_enrolled')
    policy, = _RELEASE_POLICY
    return run_owner(OwnerIssuer(policy,hardware,end),take_listener,end)


def run_owner(issuer, take_listener, end):
    path,receiver = _prepare(issuer,end)
    _require(time.monotonic()<end)
    with take_listener() as listener:
        # socket.fromfd duplicates the already nonblocking launchd FD.
        listener.setblocking(False)
        return _run(receiver,listener,path,end)


def run(issuer, listener, end):
    path,receiver = _prepare(issuer,end)
    return _run(receiver,listener,path,end)


def _run(receiver,listener,path,end):
    original = _listener(listener,path)

    def accept(timeout):
        if not select.select([listener],[],[],timeout)[0]:
            return None
        current = _listener(listener,path)
        _require(current[0]==original[0] and all(os.path.samestat(a,b)
                 for a,b in zip(current[1:],original[1:])))
        try:
            return listener.accept()[0]
        except BlockingIOError:
            return None

    return _serve(accept,receiver.serve,end)
