"""Detached, parent-bound host launcher. No authority to enroll or accept a run."""
from contextlib import contextmanager
import json
import socket
import subprocess
import sys

from .driver_runtime import verify_code_before, listener_owned
from .guest_baseline import _remaining, _recv
from .owned_adb import _POLICY, _reap
from .peer_bridge import PeerBridge, _require


@contextmanager
def launched(reader, bridge, caps, end):
    _require(sys.platform == 'darwin' and type(bridge) is PeerBridge)
    end = min(bridge.end, end)
    verify_code_before(reader.runtime, reader.candidate, reader.node, end, reader_core=reader.reader_core)
    with bridge.child_pipes() as pipes, socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen(8)
        port = listener.getsockname()[1]
        fds = tuple(s.fileno() for s in (listener, *pipes))
        core = reader.reader_core.resolve(strict=True)
        cmd = ['/usr/bin/sandbox-exec', '-p', _POLICY, str(reader.node),
               str(core/'owned-appium-child.mjs'), str(reader.runtime), str(core), *map(str, fds)]
        parent, client = socket.socketpair()
        with parent, client:
            child = None
            try:
                bridge.check(end)
                with bridge.owner.commit(end):
                    _require(bridge.owner.state == 'after' and bridge.owner.ticket is bridge.ticket
                             and bridge.owner.selected is bridge.selected)
                    _remaining(end)
                    child = subprocess.Popen(cmd, env={'LANG':'en_US.UTF-8'}, cwd='/',
                                             pass_fds=fds, stdin=client, stdout=client,
                                             stderr=subprocess.DEVNULL)
                for s in (*pipes, listener, client):
                    s.close()
                parent.settimeout(_remaining(end))
                parent.sendall(json.dumps([caps, int(_remaining(end)*1000)], allow_nan=False).encode()+b'\n')
                ready = f'{port}\n'.encode()
                _require(_recv(parent, len(ready), end) == ready)
                _require(listener_owned(child.pid, port, timeout=min(2, _remaining(end))))
                bridge.check(end)
                _require(child.poll() is None)
                _remaining(end)
                yield child, f'http://127.0.0.1:{port}'
                parent.shutdown(socket.SHUT_WR)
                _require(child.wait(timeout=min(2, _remaining(end))) == 0)
            finally:
                if child is not None and child.poll() is None:
                    _reap(child)
