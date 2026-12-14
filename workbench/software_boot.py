"""Explicit local-test v2. No root, mode or permission supplied by a request."""
import base64
import hashlib
import os
import time
from pathlib import Path

from . import station_deployment as dep
from .deployment_identity import _measure, _stamp, require

# Public points sealed into BOTH reviewed images. No default enrollment.
_ROOTS = {}
PREFIX = 'software-local-test-v2:'
READER = PREFIX + 'reader-v2:'
_DER = bytes.fromhex('3059301306072a8648ce3d020106082a8648ce3d030107034200')


def digest(data):
    return hashlib.sha256(data).digest()


def pem(point):
    require(type(point) is bytes and len(point)==65 and point[0]==4 and any(point[1:]))
    return b'-----BEGIN PUBLIC KEY-----\n'+base64.encodebytes(_DER+point)+b'-----END PUBLIC KEY-----\n'


def enrolled(policy, grant, public, release, end, *, reader=False):
    require(grant.startswith(READER) == reader)
    if reader:
        import re
        require(re.fullmatch(re.escape(READER) + r'[0-9a-f]{64}', grant))
    local = grant.startswith(PREFIX)
    require(local == (policy in _ROOTS))
    if not local:
        return None
    roots = _ROOTS[policy]
    require(type(roots) is tuple and len(roots)==2 and grant[len(PREFIX):].strip())
    keys = (public, release, *(pem(point) for point in roots))
    require(len({dep._key_identity(k,end) for k in keys})==4)
    return roots


def scope(commitments):
    # Includes the full canonical live lease claim, grant, invocation and
    # reservation signature, without exporting device identifiers.
    require(len(commitments)==64)
    return digest(b'workbench/software-local-test/2\0'+commitments)


def prefix(final, boot, commitments):
    require(len(boot)==32 and any(boot) and 0<final.epoch<2**63)
    return (b'WBC2'+final.epoch.to_bytes(8,'big')+bytes.fromhex(final.digest)
            +scope(commitments)+boot)


def split(data, n):
    require(type(data) is bytes and len(data)>n and 8<=data[n]<=72)
    stop=n+1+data[n]
    require(stop<=len(data))
    return data[:n],data[n+1:stop],data[stop:]


def check_pair(data, roots, expected, point, end):
    current,sig,rest=split(data,273)
    cert,proof,tail=split(rest,273)
    require(current==b'WBA2'+cert[4:] and cert[:108]==expected
            and any(cert[108:140]) and int.from_bytes(cert[140:144],'big')==60000
            and cert[144:209]==point and point not in roots)
    for key,msg,signature in zip(roots,(current,cert),(sig,proof),strict=True):
        dep._verify(pem(key),msg,signature,lambda:dep._budget(end))
    dep._budget(end)
    return cert,tail


def manifest(expected, policy, paths, end):
    """Extend only the signed local-test preimage; never infer a trust root."""
    from .deployment_identity import _FIRST_DEV
    if policy in _FIRST_DEV:
        from .local_operator import first_grant
        require(policy in _ROOTS and first_grant(expected['grant']))
        expected['mac_validation']='workbench.first-development/1'
    if policy not in _ROOTS:
        return
    import subprocess
    require(expected['command']=='run' and expected['limit']==60_000_000_000
            and expected['grant'].startswith(PREFIX))
    designated=[]
    for path in paths:
        result=subprocess.run(['/usr/bin/codesign','-d','-r-',str(path)],check=True,
                              capture_output=True,env={'LC_ALL':'C','PATH':'/usr/bin:/bin'},
                              timeout=dep._budget(end))
        line,=[v for v in (result.stdout+b'\n'+result.stderr).splitlines()
               if v.startswith(b'designated => ')]
        require(line[14:].strip())
        designated.append(dep._sha(line))
    require(len(set(designated))==len(designated)==2)
    expected['software_local_test_v2']={
        'points':dep._sha(b''.join(_ROOTS[policy])), 'designated':designated}
    dep._budget(end)


def grant_body(cert):
    return b'WBR2'+digest(cert)+cert[209:]


class Reservation:
    """One durable request. Only public data crosses this private directory."""
    def __init__(self, issuer, create, journal, body, signature, end):
        self.start=time.monotonic()
        issuer._check(body,end)
        self.point,self.consume=create()
        issuer._check(body,end)
        require(self.point not in (*issuer.roots,issuer.point))
        pem(self.point)
        self.commitments=digest(body)+digest(signature)
        self.expected=prefix(issuer.final,issuer.activation.id,self.commitments)
        if hasattr(issuer,'operator'):
            self.operator=issuer.operator
            self.request=(body,signature)
            issuer.activation.check(end)
            return
        # The independent reviewer supplies the challenge. The request
        # contains no signature, secret, authorizing record or shell command.
        path=Path(journal).parent/('local-'+digest(self.expected).hex()+'.request')
        self.response=path.with_suffix('.approval')
        issuer.activation.check(end)
        with path.open('xb') as out:
            os.fchmod(out.fileno(),0o600)
            out.write(self.expected+self.point+self.commitments)
            out.flush()
            os.fsync(out.fileno())
        dep._budget(end)

    def redeem(self, issuer, end):
        end=min(end,self.start+60)
        issuer.activation.check(end)
        if hasattr(self,'operator'):
            require(self.operator is issuer.operator)
            data=self.operator.issue(issuer,self,*self.request,end)
            cert,tail=check_pair(data,issuer.roots,self.expected,self.point,end)
            require(not tail and cert[209:]==self.commitments)
            return self._consume(issuer,end,cert,data,None)
        return self._external(issuer,end)

    def _external(self,issuer,end):
        while True:
            issuer.activation.check(end)
            require(issuer.lock.acquire(timeout=dep._budget(end)))
            try:
                require(issuer.stage=='redeem')
            finally:
                issuer.lock.release()
            try:
                stamp=_stamp(self.response)
                break
            except FileNotFoundError:
                time.sleep(dep._budget(end,cap=0.02))
        data=_measure(self.response,end,692)
        cert,tail=check_pair(data,issuer.roots,self.expected,self.point,end)
        require(not tail and cert[209:]==self.commitments and stamp==_stamp(self.response))
        return self._consume(issuer,end,cert,data,stamp)

    def _consume(self,issuer,end,cert,data,stamp):
        issuer.activation.check(end)
        body=grant_body(cert)
        self.stamp=stamp
        require(issuer.lock.acquire(timeout=dep._budget(end)))
        try:
            require(issuer.stage=='redeem' and self.consume is not None)
            body_claim=issuer.body
            row=issuer._check(body_claim,end)
            boot=issuer.activation
            require(boot.lock.acquire(timeout=dep._budget(end)))
            try:
                require(boot.state=='active' and boot.pid==os.getpid())
                boot._current()
                self.check(end)
                # Both record paths may wait. Validate the same lease only
                # after the last such wait, while both commit locks are held.
                from .custody_receiver import _live
                _live(row,body_claim,end)
                require(issuer.body==body_claim and issuer.stage=='redeem' and boot.state=='active')
                dep._budget(min(end,boot.end))
                # Linearization with cancel and Boot.close. Never hold
                # either lock across the external signing callback.
                sign,self.consume=self.consume,None
            finally:
                boot.lock.release()
        finally:
            issuer.lock.release()
        signature=sign(body,end)
        issuer._check(issuer.body,end)
        self.check(end)
        require(8<=len(signature)<=72)
        dep._verify(pem(self.point),body,signature,lambda:dep._budget(end))
        # The independent expected certificate travels in the authenticated
        # outer lease, not in the current-record field. Elide its second copy
        # to stay within the original 1133-byte hard ceiling.
        offset=274+data[273]
        self.wire=data[:offset]+data[offset+273:]+body+bytes([len(signature)])+signature
        self.check(end)
        with issuer.activation.lock:
            require(issuer.activation.state=='active')
            issuer.activation._current()
            self.check(end)
            issuer.activation.software=self
        return cert

    def check(self,end):
        if hasattr(self,'operator'):
            self.operator.check(end)
        else:
            require(self.stamp==_stamp(self.response))
        dep._budget(min(end,self.start+60))


def verify_channel(owner, grant, end):
    """Host verifies the authenticated reservation independently of Android."""
    plan=owner.plan
    roots=enrolled(plan.policy,plan.grant,plan.public,plan.release.proof[0],end)
    require(roots and grant[:5]==b'WBLA2' and len(grant)<=1133)
    header,sig,wire=split(grant,382)
    dep._verify(plan.public,header,sig,lambda:dep._budget(end))
    commitments=digest(owner.body)+digest(owner.proof)
    require(header[37:101]==commitments)
    expected=prefix(plan.final,owner.boot,commitments)
    _,_,suffix=split(wire,273)
    offset=len(wire)-len(suffix)
    wire=wire[:offset]+header[109:]+suffix
    cert,tail=check_pair(wire,roots,expected,header[253:318],end)
    require(cert[209:]==commitments and cert==header[109:])
    body,signature,extra=split(tail,100)
    require(not extra and body==grant_body(cert))
    dep._verify(pem(cert[144:209]),body,signature,lambda:dep._budget(end))
    plan.final.current(end)
    dep._budget(end)
