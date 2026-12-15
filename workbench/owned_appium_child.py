"""Detached, parent-bound host launcher. No authority to enroll or accept a run."""
from contextlib import contextmanager, ExitStack
import json
import os
import select
import socket
import subprocess
import sys

from .driver_runtime import verify_code_before, listener_owned
from .guest_baseline import _remaining, _recv
from .owned_adb import _POLICY, _reap
from .peer_bridge import PeerBridge, _require


def admitted(runtime, reader, bridge, caps, end):
    """Arm exactly one launch from an independently activated station."""
    from .driver_runtime import ManagedAppium
    from .station_deployment import _Deployment, _encode, _sha, CLEANUP_SECONDS
    _require(type(runtime) is ManagedAppium and runtime.detached is None and runtime.process is None
             and type(bridge) is PeerBridge and bridge.owner.sealed and bridge.phase=='unused'
             and bridge.owner.state=='after' and bridge.owner.ticket is bridge.ticket
             and bridge.owner.selected is bridge.selected)
    station=bridge.owner.plan.station
    _require(end==(bridge.end-CLEANUP_SECONDS if getattr(station,'initial_only',False) is True
                   else bridge.end))
    _require(type(station) is _Deployment and station.issued.locked() and station.pid==os.getpid()
             and station.resource==bridge.owner.lease.key
             and (station.navigation==() if getattr(station,'initial_only',False) is True else station.navigation)
             and station.observed_caps==_sha(_encode(caps))
             and reader.runtime==runtime.runtime and reader.node==runtime.node
             and reader.candidate==runtime.candidate and reader.reader_core is not None)
    from .first_site import Site
    if type(getattr(station,'host',None)) is Site:
        station.host.check_ticket(station,bridge.ticket,end)
    bridge.check(end)
    runtime.detached=_managed(runtime, reader, bridge, dict(caps), end)


@contextmanager
def _managed(runtime, reader, bridge, caps, end):
    from .driver_runtime import _verify_before, verify_toolchain
    from .lifecycle_evidence import record_start
    from .mac_guest_preflight import _peer
    _remaining(end)
    runtime.directory.mkdir(parents=True, exist_ok=False, mode=0o700)
    runtime.toolchain=_verify_before(end,verify_toolchain,runtime.sdk,runtime.java)
    _remaining(end)
    runtime.identity=verify_code_before(reader.runtime,reader.candidate,reader.node,end,
                                        reader_core=reader.reader_core)
    _remaining(end)
    image=reader.node.stat()
    _remaining(end)
    with launched(reader,bridge,caps,end,runtime=runtime) as (process,url):
        runtime.url=url
        runtime.port=int(url.rsplit(':',1)[1])
        record_start(runtime.directory,process,url,runtime.identity)

        def accepted(connection,deadline):
            # Verify this TCP connection, not a port probe. A completed
            # connect can precede accept on the inherited listener.
            limit=min(deadline,bridge.end)
            while True:
                _remaining(limit)
                _require(process.poll() is None and runtime.process is process)
                try:
                    pid=_peer(connection,image,limit)
                except subprocess.TimeoutExpired:
                    raise ValueError('driver_peer_deadline') from None
                except ValueError as error:
                    if str(error)!='guest_peer_unverified':raise
                    select.select([],[],[],min(.01,_remaining(limit)))
                    continue
                _require(pid==process.pid and process.poll() is None)
                _remaining(limit)
                return

        runtime.accepted_peer=accepted
        _remaining(end)
        bridge.check(end)
        _remaining(end)
        yield runtime


@contextmanager
def launched(reader, bridge, caps, end, *, runtime=None):
    _require(sys.platform == 'darwin' and type(bridge) is PeerBridge)
    end = min(bridge.end, end)
    # An admitted child must remain available for DELETE after startup
    # closes. Standalone probes retain their original, shorter lifetime.
    lifetime=bridge.end if runtime is not None else end
    verify_code_before(reader.runtime, reader.candidate, reader.node, end, reader_core=reader.reader_core)
    from .router_witness import RouterWitness
    with bridge.child_pipes() as pipes, socket.socket() as listener, ExitStack() as stack:
        router=bridge.owner.router if runtime is not None else RouterWitness(stack,bridge)
        _require(type(router) is RouterWitness and router.bridge is bridge and router.fds)
        _remaining(end)
        listener.bind(('127.0.0.1', 0))
        listener.listen(8)
        port = listener.getsockname()[1]
        fds = tuple(s.fileno() for s in (listener, *pipes)) + router.fds
        router.fds = ()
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
                    if runtime is not None:
                        runtime.process=child
                router.writers.close()
                for s in (*pipes, listener, client):
                    s.close()
                payload=json.dumps([caps,int(_remaining(lifetime)*1000)],allow_nan=False).encode()+b'\n'
                parent.settimeout(_remaining(end))
                parent.sendall(payload)
                ready = f'{port}\n'.encode()
                _require(_recv(parent, len(ready), end) == ready)
                _require(listener_owned(child.pid, port, timeout=min(2, _remaining(end))))
                _remaining(end)
                bridge.check(end)
                _require(child.poll() is None)
                _remaining(end)
                yield child, f'http://127.0.0.1:{port}'
                parent.shutdown(socket.SHUT_WR)
                _require(child.wait(timeout=min(2, _remaining(lifetime))) == 0)
            finally:
                if child is not None and child.poll() is None:
                    _reap(child)
