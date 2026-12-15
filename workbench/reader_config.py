"""Operator-issued, read-only original-device scope; never a session profile."""
import json
import os
import re
from pathlib import Path
import secrets
import stat

from .driver_entry import read_json

PACKAGE = 'com.pengyou.cloneapp'
SCOPE = {'schema':'workbench-guest-read/1','package':PACKAGE,
         'task':'ANDROID-UI-V1-20261201','authorization':'issue-7:7476937282',
         'operation':'registered-runner-and-helper-presence'}


def verify_original_resource(package, profile, *, component=False, qt=False):
    """No session-profile fallback and no issuer or policy from the caller."""
    from . import station_deployment as dep
    if not dep._RELEASE_POLICY:
        from .device_lease import LeaseBlocked
        raise LeaseBlocked('guest_original_resource_authority_unavailable')
    require(package == PACKAGE and set(profile)=={'serial','runtime'}
            and set(profile['runtime'])=={'sdk'})
    checked(dict(SCOPE,serial=profile['serial'],sdk=profile['runtime']['sdk']),package)
    from .reader_registration import authorize
    return authorize(profile,component=component,qt=qt)


def require(ok):
    if not ok:
        raise ValueError('guest_read_config_invalid')


def checked(value, package):
    require(type(value) is dict and value.keys()==SCOPE.keys()|{'serial','sdk'})
    require(package==PACKAGE and all(value[k]==v for k,v in SCOPE.items()))
    serial,sdk=value['serial'],value['sdk']
    require(type(serial) is str and re.fullmatch(r'[A-Za-z0-9_.:\[\]-]{1,512}',serial))
    require(type(sdk) is str and Path(sdk).is_absolute() and sdk.isprintable())
    return {'serial':serial,'runtime':{'sdk':sdk}}, {'max_seconds':30}


def load(path, package):
    return checked(read_json(path,private=True),package)


def initialize(serial_file,sdk,output):
    # Operator supplies only the previously adjudicated serial (one line);
    # never ingest a device ledger, credentials, profile JSON or shell script.
    fd=os.open(serial_file,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as f:
        info=os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid() and
                not info.st_mode & 0o077 and info.st_nlink==1 and 0<info.st_size<=514)
        raw=f.read(515)
    serial=raw.decode('ascii').removesuffix('\n').removesuffix('\r')
    value=dict(SCOPE,serial=serial,sdk=str(sdk))
    checked(value,PACKAGE)
    directory=os.open(output.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    tmp='.reader-'+secrets.token_hex(16)
    try:
        info=os.fstat(directory)
        require(info.st_uid==os.getuid() and not info.st_mode & 0o077)
        fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=directory)
        try:
            with os.fdopen(fd,'wb') as f:
                f.write(json.dumps(value,ensure_ascii=True).encode()+b'\n')
                f.flush();os.fsync(f.fileno())
            os.link(tmp,output.name,src_dir_fd=directory,dst_dir_fd=directory,follow_symlinks=False)
        finally:
            os.unlink(tmp,dir_fd=directory)
        os.fsync(directory)
    finally:
        os.close(directory)
