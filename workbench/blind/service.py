"""Bind a single device lease on the Mac. No flow registry or remote coordinator."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from .common import HERE, manifest, put, read, require, sha
from .device import identify, now, release
from .engine import blank, load_sealed
from .report import report, stats

KEY = r'[0-9a-f]{16}'
TYPES = {'xlsx':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
         'html':'text/html; charset=utf-8', 'json':'application/json; charset=utf-8'}
OUTPUT = r'features\.xlsx|report\.html|(?:inputs|cases|run|frozen|task)\.json'


class Busy(Exception):
    pass


class Manager:
    def __init__(self, root, alias, commit):
        self.mutex = threading.RLock()
        self.active = self.proc = None
        self.closing = False
        self.alias, self.commit = alias, commit
        self.config = manifest()
        self.root = root/'exploration'
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.lease = (root/'device.lock').open('a+')
        fcntl.flock(self.lease, fcntl.LOCK_EX|fcntl.LOCK_NB)
        self.index, self.uncertain = [], []
        for p in sorted(self.root.glob('*/task.json'), key=lambda x:x.stat().st_mtime, reverse=True):
            if not re.fullmatch(KEY, p.parent.name):
                continue
            task = read(p)
            if task['status']=='running':
                self.finish(p.parent, -1, '服务中断，保留现场，可新建任务')
            elif task.get('cleanup')=='unknown':
                self.uncertain.append(p.parent)
            self.index.append(p.parent.name)
        put(self.root/'index.json',self.index)

    def get(self, key):
        if not re.fullmatch(KEY, key) or key not in self.index:
            raise KeyError()
        return self.root/key

    def create(self, body, parent=None):
        with self.mutex:
            if self.active or self.closing:
                raise Busy('设备被占用')
            for p in self.uncertain[:]:
                if release(p)!='confirmed':
                    raise Busy('先前会话未确认清理，禁止重复创建')
                self.uncertain.remove(p)
            require(manifest()==self.config,'程序已更改，请重新核对构建')
            if parent:
                prev = self.get(parent)
                old = read(prev/'task.json')
                require(not body and old['status']!='running' and old['manifest']==self.config,
                        '无法使用原任务')
                package = old['target']['package']
            else:
                require(set(body)=={'device','package'} and body['device']==self.alias and
                        isinstance(body['package'],str),'仅接受设备与应用包名')
                package = body['package']
            serial, target = identify(package)
            fingerprint = sha(serial.encode())
            run = blank()
            if parent:
                require(target==old['target'] and fingerprint==old['device_key'], '设备或应用版本变化')
                before = read(prev/'run.json')
                require('plan_sha256' in before,'原任务缺少冻结用例，请重新探索')
                load_sealed(prev,before['plan_sha256'])
                run.update({k:before[k] for k in ('entries','states','depth','plan_sha256','end','elapsed','actions')})
                for row in run['entries']:
                    row.pop('replay',None)
                run['sessions'] = before['sessions'][:1]
                run['frames'] = [f for f in before['frames'] if f['name'] in {
                    key for r in run['entries'] for key in r['proof']}]
                run['frames'] = before['frames'][:max([int(f['name'].split('-')[1]) for f in run['frames']]+[0])]
            key = uuid.uuid4().hex[:16]
            folder = self.root/key
            folder.mkdir(mode=0o700)
            if parent:
                for f in run['frames']:
                    for ext in ('png','xml'):
                        name = f['name']+'.'+ext
                        data = (prev/name).read_bytes()
                        require(sha(data)==f[ext],'父任务证据不完整')
                        put(folder/name, data)
                put(folder/'frozen.json',(prev/'frozen.json').read_bytes())
                (folder/'frozen.json').chmod(0o400)
            task = dict(id=key, retest_of=parent, status='running', started=now(),
                        target=target, device_key=fingerprint, device=self.alias,
                        manifest=self.config, commit=self.commit)
            put(folder/'run.json',run)
            put(folder/'task.json',task)
            self.index.insert(0,key)
            put(self.root/'index.json',self.index)
            self.active = key
            try:
                with (folder/'worker.log').open('wb') as output:
                    self.proc = subprocess.Popen([sys.executable,'-B','-m','workbench.blind.worker',
                        str(folder),str(os.getpid())],cwd=HERE.parents[1],
                        env={**os.environ,'ANDROID_SERIAL':serial,'PYTHONNOUSERSITE':'1','PYTHONPATH':''},
                        pass_fds=(self.lease.fileno(),), start_new_session=True,
                        stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)
                threading.Thread(target=self.watch,args=(folder,self.proc)).start()
            except Exception as exc:
                self.finish(folder,-1,str(exc))
                self.proc = self.active = None
            return key

    def stop(self,key):
        with self.mutex:
            folder = self.get(key)
            if self.active==key and self.proc.poll() is None:
                (folder/'stop').touch()
                self.proc.terminate()
                return 'stopping'
            return read(folder/'task.json')['status']

    def watch(self,folder,proc):
        until = None
        while proc.poll() is None:
            if (folder/'stop').exists():
                if until is None:
                    marker=folder/'session.private.json'
                    creating=marker.exists() and 'creating' in read(marker)
                    until = time.monotonic()+(96 if creating else 15)
                if time.monotonic()>=until:
                    proc.kill()
            time.sleep(.15)
        with self.mutex:
            try:
                self.finish(folder,proc.returncode)
            finally:
                self.active = self.proc = None

    def finish(self,folder,code,error=''):
        task = read(folder/'task.json')
        run = read(folder/'run.json')
        cleanup='unknown'
        try:
            cleanup = release(folder)
        except Exception:
            pass
        if cleanup=='unknown':
            self.uncertain.append(folder)
            error = '需核对会话清理'
        stopped = (folder/'stop').exists()
        if code or error or stopped:
            status = 'stopped' if stopped and not error else 'failed'
            error = error or run.get('error') or ('任务已停止' if stopped else '执行进程中断')
            run['end'] = run['end'] or error
            put(folder/'run.json',run)
        else:
            summary = stats(run)
            status = 'failed' if summary['failed'] else 'completed' if summary['minimum_met'] else 'insufficient'
        task.update(status=status,exit_code=code,ended=now(),cleanup=cleanup,error=error)
        try:
            report(folder,task,run)
            if task['summary']['missing']:
                task.update(status='failed',error='现场证据校验失败')
        except Exception as exc:
            task.update(status='failed',error='导出失败 · '+str(exc)[:300])
        put(folder/'task.json',task)


class Handler(BaseHTTPRequestHandler):
    def send(self, value, status=200, ext='json'):
        raw=value if isinstance(value,bytes) else json.dumps(value,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type',TYPES[ext])
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Length',str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def dispatch(self):
        m=self.server.manager
        hosts={'127.0.0.1:'+str(self.server.server_port),'localhost:'+str(self.server.server_port)}
        host=self.headers.get('Host')
        if host not in hosts or self.headers.get('Origin','http://'+host)!='http://'+host:
            return self.send({'error':'仅限本机访问'},403)
        match=re.fullmatch(r'/api/tasks/('+KEY+r')(?:/(stop|retest|'+OUTPUT+'))?',self.path)
        try:
            if self.command=='GET':
                if self.path=='/':
                    return self.send((HERE/'index.html').read_bytes(),ext='html')
                if self.path=='/api/tasks':
                    return self.send(dict(device=m.alias,active=m.active,ids=m.index,
                                          manifest=m.config,commit=m.commit))
                if match:
                    key, name=match.groups()
                    folder=m.get(key)
                    if name and re.fullmatch(OUTPUT,name) and (folder/name).is_file():
                        return self.send((folder/name).read_bytes(),ext=name.rsplit('.',1)[1])
                    if not name:
                        task=read(folder/'task.json')
                        run=read(folder/'run.json')
                        task.update(phase=run['phase'],actions=run['actions'],recent=run['events'][-8:],
                                    states=len(run['states']),entries=len(run['entries']))
                        return self.send(task)
            else:
                length=int(self.headers.get('Content-Length','0'))
                require(0<length<=2048 and self.headers.get_content_type()=='application/json','请求需为 JSON')
                data=json.loads(self.rfile.read(length))
                require(isinstance(data,dict),'请求无效')
                if self.path=='/api/tasks':
                    return self.send({'id':m.create(data)},202)
                if match:
                    key, op=match.groups()
                    if op=='stop':
                        return self.send({'status':m.stop(key)})
                    if op=='retest':
                        return self.send({'id':m.create(data,key)},202)
            self.send({'error':'未找到'},404)
        except Busy as exc:
            self.send({'error':str(exc)},409)
        except KeyError:
            self.send({'error':'任务不存在'},404)
        except (ValueError,OSError,RuntimeError,subprocess.SubprocessError) as exc:
            self.send({'error':str(exc)[:250]},400)
    do_GET = do_POST = dispatch


def serve():
    os.umask(0o077)
    p=argparse.ArgumentParser()
    p.add_argument('--root',type=Path,required=True,help='原工作台共用锁目录')
    p.add_argument('--commit',required=True)
    p.add_argument('--device',default='qa-phone')
    p.add_argument('--port',type=int,default=8711)
    args=p.parse_args()
    require(re.fullmatch('[0-9a-f]{40}',args.commit),'需记录精确构建提交')
    manager=Manager(args.root.resolve(),args.device,args.commit)
    server=ThreadingHTTPServer(('127.0.0.1',args.port),Handler)
    server.manager=manager
    def shutdown(*_):
        manager.closing=True
        if manager.active:
            manager.stop(manager.active)
        threading.Thread(target=server.shutdown,daemon=True).start()
    signal.signal(signal.SIGTERM,shutdown)
    signal.signal(signal.SIGINT,shutdown)
    try:
        server.serve_forever(.2)
    finally:
        server.server_close()
        while manager.active:
            time.sleep(.1)
        manager.lease.close()


if __name__=='__main__':
    serve()
