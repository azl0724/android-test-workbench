"""Local one-shot client. Wait for this device, submit once, then only read.
Run from the isolated source root with python -B -m scripts.b01_once.
Re-run with the same state directory to resume. No app action is ever retried.
"""
import argparse
import fcntl
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import time
from workbench.blind.common import manifest, read, put, require, sha
from workbench.blind.device import adb, identify, now, rpc
from workbench.blind.verify import verify


def request(port,path='',body=None):
    conn=http.client.HTTPConnection('127.0.0.1',port,timeout=300 if body else 10)
    try:
        conn.request('POST' if body else 'GET','/api/tasks'+path,
                     json.dumps(body) if body else None,{'Content-Type':'application/json'})
        response=conn.getresponse()
        obj=json.loads(response.read())
        require(response.status==(202 if body else 200), f'HTTP {response.status}')
        return obj
    finally:
        conn.close()


def available(target):
    serial=os.environ.get('ANDROID_SERIAL')
    require(serial and sha(serial.encode())==target['device_key'],'原机选择不一致')
    result=adb('-s',serial,'shell','-T','getprop','ro.product.model')
    require(result==target['model'],'机型不符或无回执')
    selected,info=identify(target['package'])
    require(selected==serial and (info['model'],info['app_version'],info['version_code'])==
            (target['model'],target['version'],target['code']), '应用或设备版本不符')
    require(rpc('GET','/status',timeout=8).get('ready'), 'Appium 未就绪')


def advance(state_file, state, root):
    """The durable sending marker precedes POST, including when the reply is lost."""
    target=state['target']
    port=target['port']
    info=request(port)
    require(info['commit']==target['commit'] and info['manifest']==manifest()
            and info['device']==target['device'],'运行版本、策略或设备改变')
    if state['stage']=='waiting':
        require(not info['active'],'已有任务')
        available(target)
        baseline=request(port)
        require(info==baseline and not baseline['active'], '现场改变，请重新核对')
        state.update(stage='sending',prior=baseline['ids'],posted=now())
        put(state_file,state)
        receipt=request(port,body={k:target[k] for k in ('device','package')})
        state.update(stage='running',task=receipt['id'])
    elif state['stage']=='sending':
        ids=[k for k in info['ids'] if k not in state['prior']]
        if len(ids)!=1:
            state.update(stage='uncertain',reason='未取得唯一回执，已禁止重发')
            return
        state.update(stage='running',task=ids[0])
    if state['stage']=='running':
        key=state['task']
        require(re.fullmatch('[0-9a-f]{16}',key),'无有效任务编号')
        task=request(port,'/'+key)
        require(task['id']==key and task['commit']==target['commit']
                and task['device_key']==target['device_key'] and not task['retest_of']
                and task['target']['package']==target['package']
                and task['target']['model']==target['model']
                and task['target']['app_version']==target['version']
                and task['target']['version_code']==target['code'],'任务与登记目标不一致')
        state.update(status=task['status'],phase=task['phase'],actions=task['actions'])
        if task['status']!='running':
            state.update(stage='ended',cleanup=task['cleanup'],exit_code=task['exit_code'])
            if task['exit_code']==0:
                state['verified']=verify(root/'exploration'/key)


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('device','commit','model','package','version','code'):
        p.add_argument('--'+k,required=True)
    p.add_argument('--port',type=int,default=8711)
    p.add_argument('--root',type=Path,required=True)
    p.add_argument('--state',type=Path,required=True)
    args=p.parse_args()
    root=args.root.resolve()
    folder=args.state.resolve()
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    lease=(folder/'trigger.lock').open('a+')
    fcntl.flock(lease,fcntl.LOCK_EX|fcntl.LOCK_NB)
    path=folder/'receipt.json'
    serial=os.environ.get('ANDROID_SERIAL')
    require(serial,'必须指定已登记设备')
    target={k:v for k,v in vars(args).items() if k not in ('state','root')}
    target['device_key']=sha(serial.encode())
    state=read(path) if path.exists() else dict(target=target,stage='waiting',started=now())
    require(target==state['target'],'禁止变更已登记目标')
    put(path,state)
    while state['stage'] in ('waiting','sending','running'):
        if (folder/'cancel').exists() and state['stage']=='waiting':
            state.update(stage='cancelled')
            put(path,state)
            break
        state.pop('last_error',None)
        try:
            advance(path,state,root)
        except Exception as ex:
            # Private diagnostics remain local. Do not emit command lines or identifiers.
            state['last_error']=type(ex).__name__
            if isinstance(ex,subprocess.TimeoutExpired):
                state['last_error']='ADB 只读诊断超时'
            if isinstance(ex,RuntimeError):
                state['last_error']=str(ex)[:150]
            if state['stage']=='ended':
                state['stage']='verification_failed'
        state['checked']=now()
        put(path,state)
        if state['stage'] in ('waiting','sending','running'):
            time.sleep(4 if state['stage']=='running' else 60)
    print(state['stage'],state.get('task',''),flush=True)
    return 0 if 'verified' in state else 1


if __name__=='__main__':
    raise SystemExit(main())
