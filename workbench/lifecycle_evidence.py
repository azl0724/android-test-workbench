"""Private final lifecycle evidence. Recording is not permission to clear a lease."""
import hashlib
import json
import os
from pathlib import Path


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def write_exclusive(path, data):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'w') as stream:
        json.dump(data,stream,sort_keys=True,allow_nan=False);stream.write('\n');stream.flush();os.fsync(stream.fileno())


def record_start(root, process, url, identity):
    write_exclusive(Path(root)/'runtime-start.json',dict(schema='owned-runtime-start/1',
        server_pid=process.pid,endpoint_key=digest(url),
        code_identity=identity if isinstance(identity,dict) else None))


def record_final(root, profile, runtime, *, create_attempted, session, http,
                 cleanup_confirmed, no_creation_sent, clean, decision=None):
    process=runtime.process
    pid=getattr(process,'pid',None)
    code=process.poll() if process is not None else None
    data=dict(schema='owned-lifecycle/1',device_key=digest(profile['serial']),package=profile['package'],
        server_pid=pid if type(pid) is int else None,
        server_returncode=code if type(code) is int else None,
        server_started=process is not None,
        server_stopped=process is None or type(code) is int,
        session_key=digest(session) if isinstance(session,str) else None,
        create_attempted=create_attempted is True, no_creation_sent=no_creation_sent is True,
        cleanup_acknowledged=cleanup_confirmed is True,
        delete_accepted=getattr(http,'delete_accepted',False) is True,
        transport_quarantined=bool(http.quarantined) if http is not None else False,
        clean_decision=clean is True)
    if clean:
        data['requires_commit']=decision
    url=getattr(runtime,'url',None)
    data['server_endpoint_key']=digest(url) if isinstance(url,str) else None
    journal=Path(root)/'journal.jsonl'
    if journal.exists():
        prefix=journal.read_bytes()
        data['journal_prefix']={'bytes':len(prefix),'sha256':hashlib.sha256(prefix).hexdigest()}
    else:
        data['journal_prefix']=None
    # No replacement of earlier evidence, and no following an output symlink.
    start=Path(root)/'runtime-private/runtime-start.json'
    data['runtime_start_sha256']=hashlib.sha256(start.read_bytes()).hexdigest() if start.exists() else None
    write_exclusive(Path(root)/'lifecycle-final.json',data)
    if clean:
        directory=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:os.fsync(directory)
        finally:os.close(directory)
    return data
