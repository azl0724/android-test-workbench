"""Offline comparison only: signed final files do not grant activation."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import zipfile

from scripts.build_station_host import _file
from scripts.observer_issuer import approved_spki
from scripts.stage_custody_owner import contract
from workbench import custody_issuer, custody_receiver, station_exchange
from workbench import station_deployment as dep
from workbench.driver_runtime import verify_toolchain
from workbench.run_helper_builds import _BUILDS


def require(ok):
    if not ok:
        raise ValueError('deployment_input_mismatch')


def android_set(rows):
    # A stock byte digest never approves the two modified Android packages.
    names = [item.package for item in _BUILDS]+['workbench.diagnostics.observer']
    require(type(rows) is list and len(rows)==4)
    for i,(name,row) in enumerate(zip(names,rows)):
        require(type(row) is list and len(row)==3 and row[0]==name
                and all(type(v) is str and re.fullmatch('[0-9a-f]{64}',v) for v in row[1:]))
        if i<2:
            require(row[1] not in {b.sha256 for b in _BUILDS})
        if i==2:
            require(row[1:]==[_BUILDS[i].sha256,_BUILDS[i].artifact_signer])
    require(len({r[1] for r in rows})==4 and rows[0][2]==rows[1][2]==rows[3][2])


DISCOVERY = 'workbench.diagnostics.observer.permission.DISCOVER'


def check_discovery(role, tree):
    """Check the fixed aapt2 XML tree independently of the signing relation."""
    nodes = re.split(r'(?m)^ *E: ',tree)[1:]
    declarations = [node for node in nodes if
                    'android:name(0x01010003)="' + DISCOVERY + '"' in node]
    if role in ('settings','server-test'):
        require(not declarations)
        return
    require(len(declarations)==1)
    entry, = declarations
    require('android:maxSdkVersion' not in entry)
    if role == 'observer':
        require(entry.startswith('permission ') and
                re.findall(r'android:protectionLevel\(0x01010009\)=(\S+)',entry)==['0x00000002'])
    else:
        require(role=='server' and entry.startswith('uses-permission '))


def verify(root,sdk,java):
    counts,listener,journal=contract(root)
    if counts['policies']!=1:
        raise ValueError('deployment_policy_missing')
    issuer,key,_,_=approved_spki(root)
    uid,host_cd,host_hash,resource,grant,public=custody_receiver._CLIENTS[key]
    release,_,tag,command,intent,limit=custody_issuer._OWNER[key]
    _,_,owner_cd=station_exchange._PEERS[key[1]]
    verify_toolchain(sdk,java)
    end=time.monotonic()+45
    stamps={}
    def track(name):
        path=root/name
        stamps[path]=_file(path)
        return path
    def data(name,limit):
        path=track(name)
        require(0 < path.stat().st_size <= limit)
        raw=path.read_bytes()
        require(dep._sha(raw)==stamps[path][0])
        return raw
    message=data('deployment.json',16384)
    signature=data('deployment.sig',1024)
    dep._verify(release,message,signature,lambda:dep._budget(end))
    manifest=json.loads(message)
    require(type(manifest) is dict and message==dep._encode(manifest))
    def output(*args):
        done=subprocess.run(args,env={'LC_ALL':'C','JAVA_HOME':str(java),'PATH':'/usr/bin:/bin'},
            capture_output=True,timeout=dep._budget(end,cap=10))
        require(done.returncode==0)
        return (done.stdout+done.stderr).decode('utf-8')
    images=[]
    for name,cd in [('workbench-host',host_cd),('workbench-custody-owner',owner_cd)]:
        path=track(name)
        output('/usr/bin/codesign','--verify','--strict','--all-architectures',path)
        details=output('/usr/bin/codesign','-d','--verbose=4',path)
        require(re.findall(r'^CDHash=([a-f0-9]{40})$',details,re.M)==[cd]
                and 'Signature=adhoc' not in details)
        images.append([name,stamps[path][0],cd])
    require(images[0][1]==host_hash)
    tools=sdk/'build-tools/34.0.0'
    rows=[]
    for name in ('server','server-test','settings','observer'):
        apk=track(name+'.apk')
        info=output(tools/'aapt2','dump','badging',apk)
        pkg,=re.findall(r"^package: name='([^']+)'",info,re.M)
        check_discovery(name,output(tools/'aapt2','dump','xmltree','--file','AndroidManifest.xml',apk))
        cert=output(tools/'apksigner','verify','--print-certs',apk)
        signer,=re.findall(r'^Signer #\d+ certificate SHA-256 digest: ([a-f0-9]{64})$',cert,re.M)
        rows.append([pkg,stamps[apk][0],signer])
    android_set(rows)
    with zipfile.ZipFile(apk) as z:
        asset='assets/workbench/issuer.spki'
        require(z.namelist().count(asset)==1 and z.getinfo(asset).file_size==len(issuer)
                and z.read(asset)==issuer)
    expected=dict(schema='workbench.deployment-inputs/1',policy=list(key),issuer=dep._sha(public),
                  resource=resource,grant=grant,uid=uid,listener=listener,journal=journal,
                  command=command,intent=intent,limit=limit,key_ref_digest=dep._sha(tag),
                  mac=images,android=rows,runtime=[b.sha256 for b in _BUILDS])
    require(message==dep._encode(expected))
    verify_toolchain(sdk,java)
    require(all(_file(path)==stamp for path,stamp in stamps.items()))
    dep._budget(end)
    return dep._sha(message)


if __name__=='__main__':
    if len(sys.argv)!=4:
        raise SystemExit('expected PRIVATE_DIRECTORY SDK JAVA_HOME')
    try:
        digest=verify(*map(Path,sys.argv[1:]))
    except Exception as failure:
        print('deployment_policy_missing' if str(failure)=='deployment_policy_missing'
              else 'deployment_inputs_unconfirmed')
        raise SystemExit(2)
    print('offline input comparison only; no deployment authority:',digest)
