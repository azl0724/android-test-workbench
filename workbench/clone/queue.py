"""Local FIFO sharing the pinned B-01 workbench lease. Never stop or replace its server."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
import traceback

from ..blind import device
from ..blind.common import canonical, put, read, require, sha
from ..blind.device import Phone, identify, release, now
from . import idle_evidence, baseline, lifecycle, navigation, report, verify
from .port import HOST, PROBE, Port, home, nodes

HERE = Path(__file__).resolve().parent
LIMITS = report.CONTRACT['policy']


def build():
    files = [*HERE.glob('*.py'), HERE / 'contract.json', *HERE.with_name('blind').glob('*.py'),
             HERE.with_name('blind') / 'policy.json', HERE.parent / 'explore.py', HERE.parent / '__init__.py']
    return sha(canonical({str(p.relative_to(HERE.parent)):sha(p.read_bytes()) for p in files}))


def source(root):
    """Derive the original task by its immutable run digest, not a private ID in source."""
    match = []
    for p in (root / 'exploration').glob('*/run.json'):
        if re.fullmatch('[0-9a-f]{16}', p.parent.name) and not p.parent.is_symlink() and not p.is_symlink():
            if sha(p.read_bytes()) == report.BASE['sha256']['run.json']:
                match.append(p.parent)
    require(len(match) == 1, '未找到唯一冻结任务')
    return match[0]


def exclusive(path):
    require(not path.is_symlink(), '锁路径无效')
    handle = path.open('a+')
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return handle
    except BaseException:
        handle.close()
        raise


def review_record(task, *, automatic):
    """Bind a new paired review to the submission, preserving old explicit opt-ins."""
    data = dict(key=task['key'], submission_sha256=task['submission_sha256'],
                review='codex-deputy-v1')
    if automatic:
        return dict(data, source='paired-default')
    return dict(data, explicit=True)


def matches_review(task, raw):
    # Compare canonical bytes so duplicate keys and integers posing as booleans fail.
    return (task.get('origin') == 'console' and task.get('profile') == 'paired'
            and bool(task.get('key')) and bool(task.get('submission_sha256'))
            and any(raw == canonical(review_record(task, automatic=auto))
                    for auto in (True, False)))


def frozen(path, data):
    raw = canonical(data)
    with path.open('xb') as out:
        out.write(raw)
        out.flush()
        os.fsync(out.fileno())
    path.chmod(0o400)
    return sha(raw)


def merge(first, replay):
    require(verify.plan(first) == verify.plan(replay), '复测变更了预期')
    for row, second in zip(first, replay):
        if not row['first']:
            continue
        row['replay'] = second['first']
        if row['status'] == 'failed' or second['status'] == 'failed':
            row.update(status='failed', reason=second['reason'] if second['status']=='failed' else row['reason'])
        elif row['first']['passed'] and row['replay'] and row['replay']['passed']:
            row.update(status='verified', reason='')
        elif row['first']['passed']:
            row.update(status='blocked', reason=second['reason'])
    return first


def bindings(cases, stage):
    return [dict(id=r['id'], **{k:r[stage][k] for k in ('session','before','after')})
            for r in cases if r[stage] is not None]


class Capture:
    def __init__(self, folder):
        self.folder = folder
        self.frames = []
        self.phone = None

    def __call__(self):
        phone = self.phone
        require(phone.front() in (HOST, PROBE), '已离开测试范围')
        view, xml, png, front = phone.observe()
        require(front in (HOST, PROBE) and phone.front() == front, '采集期间前台变化')
        name = 'frame-%05d' % (len(self.frames)+1)
        proof = dict(name=name, xml=sha(xml), png=sha(png))
        put(self.folder / (name+'.xml'), xml)
        put(self.folder / (name+'.png'), png)
        (phone.folder / 'pending.xml').unlink(missing_ok=True)
        view.xml, view.front = xml.decode(), front
        self.frames.append(dict(session=phone.details['session_alias'], front=front, at=now(), **proof))
        put(self.folder / 'frames.json', self.frames)
        return view, proof


def _identify_operation(cmd):
    # Match only the argument shapes used by blind.device.identify. Neither
    # the executable path nor the selected serial belongs in diagnostics.
    match cmd:
        case [_, 'devices', '-l']:
            return 'select_device'
        case [_, '-s', _, 'shell', 'getprop', 'ro.product.model']:
            return 'read_model'
        case [_, '-s', _, 'shell', 'getprop', 'ro.build.version.sdk']:
            return 'read_sdk'
        case [_, '-s', _, 'shell', 'dumpsys', 'package', package] if package == HOST:
            return 'read_package'
        case [_, '-s', _, 'shell', 'cmd', 'package', 'resolve-activity', '--brief',
              '-a', device.MAIN, '-c', device.LAUNCHER, '-p', package] if package == HOST:
            return 'resolve_activity'
        case _:
            return 'unknown'


def _timeout_details(exc, stage, preflight, started):
    limit = exc.timeout
    if type(limit) not in (int, float) or not 0 < limit <= sys.float_info.max:
        limit = None
    return dict(stage=stage, preflight=preflight, operation=_identify_operation(exc.cmd),
                timeout_seconds=limit, elapsed_seconds=round(time.monotonic() - started, 3),
                session_created=False)


def _before_session(exc, phase, phone):
    # Phone.connect assigns serial/details immediately after identify, before any RPC.
    # Require evidence of that exact call and an empty, newly created phase directory.
    if (not isinstance(phone, device.Phone) or phone.serial or phone.details or phone.route is not None
            or _identify_operation(exc.cmd) == 'unknown'):
        return False
    if not any(frame.f_code is getattr(device.identify, '__code__', None)
               for frame, _ in traceback.walk_tb(exc.__traceback__)):
        return False
    try:
        return not any(phase.iterdir())
    except OSError:
        return False


def execute(folder, ref, rows, task):
    target = read(ref / 'task.json')
    sessions, capture = [], Capture(folder)
    index = dict(bindings=[], baseline_ids=[r['id'] for r in rows])
    original = None
    for stage in ('first','replay'):
        if stage == 'replay':
            for name, digest in (('frozen', index['plan_sha256']), ('program',index['program_sha256'])):
                require(sha((folder/(name+'.json')).read_bytes()) == digest, '复测计划已变更')
            data = read(folder / 'program.json')
            chain, entries, program = data['chain'], data['entries'], data['program']
            require(verify.plan(chain+entries) == read(folder/'frozen.json'), '复测前计划不符')
        require(build() == task['build'], '运行文件已更改')
        started = time.monotonic()
        try:
            serial, current = identify(HOST)
        except subprocess.TimeoutExpired as exc:
            task['identify_timeout'] = _timeout_details(exc, stage, 'queue', started)
            raise
        if sha(serial.encode()) != target['device_key'] or current != target['target']:
            task['restored'] = True
            raise RuntimeError('设备或版本与原任务不符')
        deadline = time.monotonic() + LIMITS['max_seconds']
        phase = folder / stage
        phase.mkdir(mode=0o700)
        def guard():
            require(not (folder/'stop').exists() and time.monotonic() < deadline, '任务停止或超时')
        phone = Phone(phase, guard)
        capture.phone = phone
        session = dict(token='ATW'+secrets.token_hex(8), cleanup='unknown', stage=stage)
        previously_restored = task.get('restored') is True
        connect_timeout = None
        task.update(phase=stage, cleanup='unknown',restored=False)
        put(folder/'task.json',task)
        try:
            started = time.monotonic()
            try:
                info = phone.connect(current)
            except subprocess.TimeoutExpired as exc:
                if _before_session(exc, phase, phone):
                    connect_timeout = _timeout_details(exc, stage, 'connect', started)
                raise
            session['alias'] = info['session_alias']
            require(phone.serial == serial and not any(s['alias']==session['alias'] or
                    s['token']==session['token'] for s in sessions), '设备或独立会话核对失败')
            sessions.append(session)
            put(folder/'sessions.json', sessions)
            phone.action('activate', '/execute/sync',
                         {'script':'mobile: activateApp','args':[{'appId':HOST}]})
            port = Port(phone, capture)
            port.required_baseline = original
            result = lifecycle.run(port, session['token'])
            put(phase/'chain.json', result)
            created = port.dirty or port.input_dirty or result[3]['first'] is not None
            restored = not (port.dirty or port.input_dirty) and (
                not created or bool(result[-1]['first'] and result[-1]['first']['passed']))
            task['restored'] = restored
            put(folder/'task.json',task)
            if stage == 'first':
                original = (getattr(port,'inventory',None), getattr(port,'original',None))

            ready = False
            if restored and result[0]['first'] and result[0]['first']['passed'] and phone.front() == HOST:
                try:
                    home(nodes(phone.source()))
                    ready = True
                except lifecycle.Blocked:
                    pass
            if stage == 'first':
                chain = result
                if ready:
                    entries, program = navigation.discover(phone, capture, rows, port.actions)
                else:
                    entries, program = blocked_entries(rows, port)
            else:
                chain = merge(chain, result)
                if ready:
                    entries = navigation.replay(phone, capture, entries, program, port.actions)
                else:
                    mapping = {row['id']:row for row in entries}
                    navigation.merge_actions(mapping,program,port.actions,port.session)
            if stage == 'first':
                # Keep alternatives seen in the picker, per-instance options and dialogs,
                # even when they were never dispatched by either explorer.
                seen = {r['id'] for r in entries}
                frozen_keys = {(r['from'], r['entry']['key']) for r in rows}
                for fid, (state, raw, entry, op) in port.inventory_entries.items():
                    if (state,raw['key']) in frozen_keys or fid in seen:
                        continue
                    reason = raw['reason'] if raw['reason'] in navigation.REASONS else '不属于已证实的本轮操作范围'
                    row = navigation._row(fid, entry, [entry], reason)
                    row['steps'].insert(0,'从首页进入链路步骤 ' + op)
                    entries.append(row)
                    seen.add(fid)
                program['sha256'] = sha(canonical([entries,{k:v for k,v in program.items() if k!='sha256'}]))
            cases = chain + entries
            index['bindings'].extend(bindings(cases,stage))
            if stage == 'first':
                index['plan_sha256'] = frozen(folder/'frozen.json',verify.plan(cases))
                index['program_sha256'] = frozen(folder/'program.json',
                    dict(chain=chain,entries=entries,program=program))
            put(folder/'evidence.json',index)
            report.export(folder, HOST, cases)
        finally:
            try:
                session['cleanup'] = release(phase)
                if connect_timeout and session['cleanup'] == 'not_created':
                    task['identify_timeout'] = connect_timeout
                    task['restored'] = previously_restored
            finally:
                task['cleanup'] = session['cleanup']
                put(folder/'task.json',task)
                put(folder/'sessions.json',sessions)
        require(session['cleanup']=='confirmed' and task.get('restored'), '清理或还原未确认')
        if stage == 'first' and not all(r['first'] and r['first']['passed'] for r in chain):
            return 1 if any(r['status']=='failed' for r in cases) else 2
    require(build() == task['build'], '执行中源码变化')
    require(baseline.load(ref)==rows, '历史基线在两轮之间发生变化')
    return verify._before_finish(folder)


def blocked_entries(rows, port):
    """Preserve the complete denominator even if navigation could not start."""
    cases = {}
    keys = {}
    for r in rows:
        keys[r['from'], r['entry']['key']] = r['id']
        cases[r['id']] = navigation._row(r['id'], r['entry'], [s['entry'] for s in r['path']],
                                         '全链路中断，未安全恢复到首页，未执行此入口')
    program = dict(session=port.session,events=[],business=[])
    navigation.merge_actions(cases,program,port.actions,port.session,baseline=keys)
    entries = list(cases.values())
    program['sha256'] = sha(canonical([entries,program]))
    return entries, program


def confirmed_abort(folder, task):
    """Read-only exception for one proven failed creation, never a retry."""
    if not (folder.parent.name == 'clone-v1' and re.fullmatch('ex-[a-f0-9]{16}', folder.name)
            and task.get('key') == task.get('id') == folder.name
            and task.get('profile') == 'explore' and task.get('origin') == 'console'
            and task.get('capture_mode') == 'paired-v1' and task.get('status') == 'blocked'
            and task.get('cleanup') == 'unknown' and task.get('restored') is True and task.get('exit_code') == 2
            and task.get('active', False) is False and task.get('checking', False) is False):
        return False
    from . import launch_evidence
    try:
        if launch_evidence.confirmed_abort(folder) is not True:
            return False
        marker = idle_evidence.read(folder/'session.private.json')
        return (isinstance(marker, dict) and set(marker) == {'creating'}
                and isinstance(marker['creating'], str) and bool(marker['creating'])
                and idle_evidence.read(folder/'task.json') == task)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        return False


def sessions_closed(folder, *, reviewed_first=False, abort_task=None):
    # Only inspect the known local queue layouts. Older workspaces have
    # their own, independently verified private driver exit protocol.
    for phase in (folder, folder/'first', folder/'replay'):
        if phase.is_symlink() or (phase.exists() and not phase.is_dir()):
            return False
        marker = phase/'session.private.json'
        if reviewed_first and phase == folder/'first':
            continue  # The old, individually verified marker stays unchanged.
        if abort_task is not None and phase == folder:
            # Never extend this exception to a missing marker, an acquired
            # session, a second phase or evidence changed since admission.
            if not confirmed_abort(folder, abort_task):
                return False
            continue
        if os.path.lexists(marker):
            try:
                state = idle_evidence.read(marker)
            except (OSError, ValueError):
                return False
            if (not isinstance(state, dict) or state.get('closed') is not True
                    or 'id' in state or 'creating' in state):
                return False
    return True


def _scan(root):
    """Use the same prior-task rules for display, admission and dispatch.

    Reading the queue never opens a device or creates a lock. Only work()
    may dispatch and it always scans again under both leases.
    """
    queue = root/'clone-v1'
    tasks = []
    aborted = None
    continuation = root/'.unlaunched-v1'
    terminal = {'completed', 'finished', 'verified', 'failed', 'blocked',
                'stopped', 'insufficient', 'passed'}
    for parent in (root, root/'exploration', queue):
        require(not parent.is_symlink(), '任务路径不符')
        if not parent.exists():
            continue
        local = parent == queue
        for folder in sorted(parent.iterdir()):
            if folder == continuation:
                continue  # This evidence tree is never a FIFO task.
            if local:
                require(not folder.is_symlink(), '任务路径不符')
            if not folder.is_dir():
                continue
            path = folder/'task.json'
            if not os.path.lexists(path):
                # A writer can exit after creating a task directory. A missing
                # ledger cannot establish that this task has no live session.
                if local and re.fullmatch('[A-Za-z0-9_-]{1,64}', folder.name):
                    return folder, []
                continue
            require(not (path.is_symlink() or folder.is_symlink()) and path.is_file(), '任务路径不符')
            task = read(path)
            require(isinstance(task, dict), '任务记录不完整')
            status = task.get('status')
            reviewed = (local and status == 'blocked' and task.get('restored') is False
                        and task.get('cleanup') == 'unknown' and task.get('version') == '0.3.0-preview.11'
                        and idle_evidence.reconciled(folder) and read(path) == task)
            abort = local and confirmed_abort(folder, task)
            if abort:
                if aborted is not None:
                    return folder, []
                aborted = folder
            if ((status not in terminal and not (local and status == 'queued'))
                    or task.get('checking', False) is not False or task.get('active', False) is not False
                    or (not reviewed and not abort and task.get('cleanup') not in (None, 'confirmed', 'not_created'))):
                return folder, []
            if local and not sessions_closed(folder, reviewed_first=reviewed, abort_task=task if abort else None):
                return folder, []
            if not reviewed and task.get('restored', True) is not True and not (
                    local and task.get('restored') is False
                    and idle_evidence.no_change(folder) and read(path) == task):
                return folder, []
            if local and task['status'] == 'queued':
                tasks.append((task['queued'], path, task))
    # An orphan claim or sidecar is not evidence of a closed session. Its
    # exact contents are checked by confirmed_abort on the original ledger.
    if os.path.lexists(continuation):
        if (aborted is None or continuation.is_symlink() or not continuation.is_dir()
                or set(os.listdir(continuation)) != {aborted.name, aborted.name+'.claim.json'}):
            return continuation, []
    return None, tasks


def unresolved(root):
    """Return a blocking task directory, never treating a queued request as active."""
    return _scan(root)[0]


def enqueue(root, key, profile='legacy', *, origin='cli', package=None, require_idle=False,
            explore_only=False, capture_mode=None):
    require(re.fullmatch('[A-Za-z0-9_-]{1,64}',key), '无效任务键')
    require(profile in ('legacy', 'paired', 'explore'), '未知任务类型')
    explore = profile == 'explore'
    require(not explore_only or (explore and origin == 'console'), '本轮仅允许通用探索')
    require(capture_mode is None or (explore_only is True and capture_mode == 'paired-v1'),
            '专用采集模式不明')
    if explore:
        from . import exploration
        exploration.validate(key, origin, package)
    else:
        require(package is None, '该模式不接受目标包名')
    if profile != 'legacy':
        require((root/'device.lock').is_file() and not (root/'device.lock').is_symlink(), '非原工作台')
    queue = root / 'clone-v1'
    queue.mkdir(mode=0o700, exist_ok=True)
    require(not queue.is_symlink(), '队列目录无效')
    folder = queue / key
    with exclusive(queue/'queue.lock'):
        if explore_only:
            blocker, waiting = _scan(root)
            if blocker is not None or waiting or folder.exists():
                return None
        elif require_idle and unresolved(root) is not None:
            return None
        if folder.exists():
            require(not folder.is_symlink(), '任务目录无效')
            prior = read(folder/'task.json')
            require(prior.get('profile', 'legacy') == profile, '任务类型冲突')
            if explore:
                require(prior['package'] == package and prior['origin'] == origin, '探索目标冲突')
            return prior
        task = dict(key=key, queued=time.time_ns(), status='queued', exit_code=2)
        if explore:
            task.update(exploration.prepare(key, origin, package))
            if capture_mode is not None:
                task['capture_mode'] = capture_mode
        elif profile == 'paired':
            from .paired import prepare
            require(origin in ('cli','console'), '未知提交入口')
            task.update(prepare(), origin=origin)
        else:
            task['build'] = build()
            rows = baseline.load(source(root))
        folder.mkdir(mode=0o700)
        if profile == 'legacy':
            put(folder/'uncovered.json', baseline.uncovered(rows))
        else:
            task['submission_sha256'] = frozen(folder/'submission.json', task)
        put(folder/'task.json',task)
        return task


def work(root, *, only=None, explore_only=False, capture_mode=None):
    queue = root/'clone-v1'
    require((root/'device.lock').is_file() and queue.is_dir() and not queue.is_symlink(), '非原工作台')
    with exclusive(root/'device.lock') as lease:
        with exclusive(queue/'queue.lock'):
            blocker, tasks = _scan(root)
            require(blocker is None, '其他任务运行中或清理未确认')
            require(tasks, '没有待执行任务')
            _, path, task = min(tasks)
            require(path.parent.name == task['key'] and not path.parent.is_symlink()
                    and not path.is_symlink(), '任务路径不符')
            paired = task.get('profile') == 'paired'
            explore = task.get('profile') == 'explore'
            # Never infer a device capture opt-in from disk or the parent shell.
            require(('capture_mode' not in task and capture_mode is None) or
                    (explore_only is True and task.get('capture_mode') == capture_mode == 'paired-v1'),
                    '排队时与本轮采集模式不一致')
            if explore_only:
                # Bind the selected profile again under both leases. A key
                # alone cannot attest which worker the disk record selects.
                require(explore and task.get('origin') == 'console' and only == task['key']
                        and re.fullmatch('ex-[0-9a-f]{16}', only), '本轮仅允许指定的通用探索')
            if only is not None:
                require((paired or explore) and task['key'] == only, '有更早的待执行任务')
            if explore:
                require(only == task['key'], '探索任务须从工作台明确发起')
            elif not paired:
                ref = source(root)
                rows = baseline.load(ref)
                require(build() == task['build'], '排队后构建变化')
            task.update(status='running',started=now(),restored=True)
            put(path, task)
        if explore:
            from .exploration import execute_exploration
            return execute_exploration(path.parent, task, lease, capture_mode=capture_mode)
        try:
            if paired:
                from .paired import execute_pair
                code = execute_pair(path.parent, task)
            else:
                code = execute(path.parent,ref,rows,task)
        except Exception as exc:
            code = 2
            if paired:
                from .paired import explain
                task['error'] = explain(exc)
            else:
                task['error'] = type(exc).__name__
            if type(exc) is RuntimeError and str(exc) in (
                '设备或版本与原任务不符','清理或还原未确认','未选定唯一在线设备，请核对现有 ADB 连接',
                '两轮数据基线不一致','复测计划已变更','设备或独立会话核对失败','运行文件已更改'):
                task['error'] = str(exc)
        task.update(status={0:'verified',1:'failed',2:'blocked'}[code],ended=now(),exit_code=code)
        task['artifacts'] = {n:sha((path.parent/n).read_bytes()) for n in
            ('cases.json','report.html','features.xlsx','frames.json','sessions.json','evidence.json')
            if (path.parent/n).is_file()}
        put(path,task)
        return task


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(description='Clone App 本机工作台队列。使用 B-01 原锁目录。')
    parser.add_argument('operation',choices=('audit','enqueue','work','status'))
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--key',default='clone-v1-01')
    parser.add_argument('--profile', choices=('legacy', 'paired'), default='legacy')
    args = parser.parse_args(argv)
    root = args.root.resolve()
    try:
        require(re.fullmatch('[A-Za-z0-9_-]{1,64}',args.key), '无效任务键')
        if args.operation == 'audit':
            rows = baseline.load(source(root))
            print(json.dumps(baseline.uncovered(rows),ensure_ascii=False,indent=2))
            return 0
        if args.operation == 'enqueue':
            task = enqueue(root, args.key, profile=args.profile, require_idle=args.profile == 'paired')
            require(task is not None, '前序任务或清理未确认，未提交')
        elif args.operation == 'work':
            task = work(root, only=args.key if args.profile == 'paired' else None)
        else:
            task = read(root/'clone-v1'/args.key/'task.json')
        print(json.dumps(task,ensure_ascii=False,indent=2))
        return 0 if args.operation=='enqueue' and task['status']=='queued' else task['exit_code']
    except BlockingIOError:
        print('同一工作台锁被占用。队列未抢占设备。',file=sys.stderr)
    except (RuntimeError, baseline.InvalidBaseline) as exc:
        print(str(exc),file=sys.stderr)
    except (OSError, LookupError, ValueError):
        print('工作台数据不可用，未重新发起动作。',file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main())
