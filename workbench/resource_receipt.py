"""Recipient-side primitives only. No CLI trust roots, issuer or device I/O."""
from dataclasses import dataclass
import hashlib
import json
import re
import secrets
import subprocess
import tempfile
import time
from pathlib import Path

from .reader_config import PACKAGE


@dataclass(frozen=True)
class Challenge:
    nonce: str
    target: str
    lease: str
    expires_ns: int

    def message(self):
        return json.dumps(['workbench.local-reader/1','ANDROID-UI-V1-20261201',
                           'issue-7','rev1','local-mac','selected-package-presence',PACKAGE,
                           self.nonce,self.target,self.lease,self.expires_ns],
                          separators=(',',':')).encode('ascii')


def issue_challenge(lease, seconds=10):
    if (not lease.acquired or lease.finished or not lease.verification_key or
            type(seconds) is not int or not 0 < seconds <= 30):
        raise ValueError('guest_grant_scope')
    return Challenge(secrets.token_hex(32),lease.key,lease.verification_key,
                     time.monotonic_ns()+seconds*1_000_000_000)


def consume(lease, challenge, signature, *, issuer_public_pem):
    """The future trusted host MUST supply its independently pinned public key.

    Never take this argument or an issuer selection from an invocation, profile,
    page, or accompanying receipt. The issuer must verify the target against
    its own ledger; it must not offer a blind signature of caller challenges.
    Returns no reusable permission or guest socket.
    """
    def fresh():
        left=challenge.expires_ns-time.monotonic_ns()
        if not 0 < left <= 30_000_000_000:
            raise ValueError('guest_grant_expired')
        if (not lease.acquired or lease.finished or lease.key!=challenge.target
                or not lease.verification_key or lease.verification_key!=challenge.lease):
            raise ValueError('guest_grant_binding')
        return left/1e9
    if (type(challenge) is not Challenge or type(challenge.expires_ns) is not int or
            not all(type(v) is str and re.fullmatch('[0-9a-f]{64}',v)
                    for v in (challenge.nonce,challenge.target,challenge.lease)) or
            type(signature) is not bytes or not 1<=len(signature)<=1024 or
            type(issuer_public_pem) is not bytes or len(issuer_public_pem)>8192 or
            not issuer_public_pem.startswith(b'-----BEGIN PUBLIC KEY-----\n')):
        raise ValueError('guest_grant_invalid')
    fresh()
    message=challenge.message()
    with tempfile.TemporaryDirectory() as temp:
        key=Path(temp)/'issuer.pub';sig=Path(temp)/'receipt.sig'
        key.write_bytes(issuer_public_pem);sig.write_bytes(signature)
        p=subprocess.run(['/usr/bin/openssl','dgst','-sha256','-verify',str(key),
                          '-signature',str(sig)],input=message,stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL,timeout=fresh(),env={'LC_ALL':'C'})
        if p.returncode:
            raise ValueError('guest_grant_signature')
    lock=lease._verification_lock
    if not lock.acquire(timeout=fresh()):
        raise ValueError('guest_grant_expired')
    try:
        fresh()
        with lease.verification_claim('rev1:'+challenge.nonce,hashlib.sha256(message).hexdigest(),
                                      challenge.expires_ns/1e9,time.monotonic):
            fresh()
    finally:lock.release()
