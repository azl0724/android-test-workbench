"""A single bounded appium-adb shell operation, not a general ADB proxy."""
import hashlib
import json
from pathlib import Path
import socket
import subprocess

from .guest_baseline import _remaining
from .driver_runtime import verify_code_before
from .owned_adb import _POLICY, _reap
from .ui_profile import owned_adb_options


def read(runtime, address, transport, script, deadline, execute):
    host, port = address
    sealed=host=='sealed-unix'
    options={'binding':port} if sealed else owned_adb_options(address)
    prefix=['sealed-unix',port] if sealed else ['-H',host,'-P',str(port)]
    if type(transport) is not int or not 0 < transport < 2**64:
        raise ValueError('driver_reader_binding')
    core = getattr(runtime, 'reader_core', None)
    verify_code_before(runtime.runtime, runtime.candidate, runtime.node, deadline, reader_core=core)
    module = runtime.runtime / 'node_modules/appium-uiautomator2-driver/node_modules/appium-adb/build/lib/adb.js'
    worker = Path(__file__).resolve().with_suffix('.mjs')
    command = ['/usr/bin/sandbox-exec', '-p', _POLICY, str(runtime.node), str(worker), str(module)]
    if core is not None:
        command.extend([str(core),str(runtime.runtime)])
    control, client = socket.socketpair()
    with control, client:
        def send(value):
            control.settimeout(_remaining(deadline))
            control.sendall(json.dumps(value).encode() + b'\n')

        def receive():
            buf = bytearray()
            while len(buf) < 8192:
                control.settimeout(_remaining(deadline))
                chunk = control.recv(8192 - len(buf))
                if not chunk:
                    break
                buf.extend(chunk)
                if b'\n' in buf:
                    if buf.count(b'\n') != 1 or buf[-1:] != b'\n':
                        break
                    return json.loads(buf)
            raise ValueError('driver_reader_frame')

        _remaining(deadline)
        child = subprocess.Popen(command, stdin=client, stdout=client, stderr=subprocess.DEVNULL,
                                 env={'LANG':'en_US.UTF-8'}, cwd='/', close_fds=True)
        try:
            client.close()
            send([options, str(transport), script])
            if receive() != [*prefix, '-t', str(transport), 'shell', script]:
                raise ValueError('driver_reader_request')
            # Never execute strings supplied by the child. The callback sends
            # the constant query after checking lease, peer and generation.
            builds, raw = execute()
            send(raw.decode('ascii'))
            if receive() != hashlib.sha256(raw).hexdigest():
                raise ValueError('driver_reader_response')
            status = child.wait(timeout=_remaining(deadline))
            control.settimeout(_remaining(deadline))
            if status != 0 or control.recv(1):
                raise ValueError('driver_reader_exit')
            _remaining(deadline)
            return builds
        finally:
            if child.poll() is None:
                _reap(child)
