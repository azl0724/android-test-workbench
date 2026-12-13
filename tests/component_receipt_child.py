"""Offline child: real CLI/stdio and lease, synthetic transport and confirmation."""
from contextlib import contextmanager,ExitStack
import json
import os
from pathlib import Path
import socket
import struct
import sys
import threading
from unittest.mock import Mock,patch

from workbench import component_commit as cc
from workbench import cli
from workbench.device_lease import DeviceLease
from workbench.reader_config import SCOPE


def run(mode):
    root=Path.home()
    lease=DeviceLease('fixture')
    with lease:pass
    cfg=root/'config'
    cfg.write_text(json.dumps(dict(SCOPE,serial='fixture',sdk=str(root))));cfg.chmod(0o600)
    counter=[]
    @contextmanager
    def selected(*args):
        with _pair() as (client,peer):
            def answer():
                peer.settimeout(3);req=b''
                while len(req)<len(cc._FRAME):
                    chunk=peer.recv(len(cc._FRAME)-len(req))
                    if not chunk:return
                    req+=chunk
                assert req==cc._FRAME
                counter.append(1)
                good=b'com.pengyou.cloneapp/.Fixture\n'
                peer.sendall(b'OKAY'+struct.pack('<BI',1,len(good))+good+struct.pack('<BI',3,1)+b'\0')
                peer.shutdown(socket.SHUT_WR)
            thread=threading.Thread(target=answer);thread.start()
            try:yield client,{'reply':'OKAY','transport_id':7},lambda:None,lambda:None
            finally:client.close();thread.join(4)
    def perform(op):
        if mode.startswith('zero'):raise ValueError('attended_not_authorized')
        op._consume()
    pread=os.pread
    def read(fd,size,offset):
        if size==16385:
            if mode.endswith('read_error'):raise OSError('fixture read error')
            if mode.endswith('short_read'):return pread(fd,size,offset)[:-1]
            if mode.endswith('bad_decode'):return b'\xff\n'
        return pread(fd,size,offset)
    with ExitStack() as faults,patch.object(cc,'retained_selection',selected), \
            patch('workbench._mac_attended',Mock(console_session=lambda:7,perform_component=perform),create=True), \
            patch('workbench.component_journal.os.pread',read):
        if mode.endswith('short_write'):
            faults.enter_context(patch.object(cli,'_write_receipt_bytes',lambda fd,data:os.write(fd,data[:-1])))
        if mode.endswith('broken_pipe'):
            rd,wr=os.pipe();os.close(rd);os.dup2(wr,sys.stdout.fileno());os.close(wr)
        if mode.endswith('flush_error'):
            faults.enter_context(patch.object(sys.stdout,'flush',side_effect=OSError('fixture flush error')))
        rc=cli.main(['inspect-quarantine','--guest-read-config',str(cfg),'--attended-launcher-component'])
    (root/'count').write_text(str(len(counter)))
    return rc


@contextmanager
def _pair():
    a,b=socket.socketpair()
    with a,b:yield a,b


if __name__=='__main__':sys.exit(run(sys.argv[1]))
