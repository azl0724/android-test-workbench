"""Serve read-only exploration from the console FIFO, under the existing device lease."""
import os
from pathlib import Path
import re
import subprocess
import sys

from ..blind.common import canonical, manifest, put, read, require, sha
from ..blind.device import CAPTURE_REASONS, identify, now
from ..blind.engine import blank
from ..blind.report import report, stats
from ..blind.verify import verify
from . import queue

ROOT = Path(__file__).resolve().parents[2]
BINDING = '缺少原工作台设备绑定或记录不一致，未连接设备'
MISMATCH = '当前设备与原工作台登记不一致'
CHANGED = '任务提交内容或工作台版本已变化'
UNCERTAIN = '会话清理未确认，请核对后再运行'
STOP = '任务已停止'


def validate(key, origin, package):
    require(origin == 'console' and re.fullmatch(r'ex-[0-9a-f]{16}', key), '探索任务来源无效')
    require(isinstance(package, str) and len(package) <= 255 and
            re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+', package),
            '无效的应用包名')


def prepare(key, origin, package):
    validate(key, origin, package)
    source = ROOT / 'SOURCE_COMMIT'
    revision = source.read_text('ascii').strip() if source.exists() else 'checkout'
    require(revision == 'checkout' or re.fullmatch('[0-9a-f]{40}', revision), CHANGED)
    operator = {name: sha((ROOT/'workbench'/name).read_bytes()) for name in
                ('console.py', 'console.html', '__main__.py', 'clone/queue.py', 'clone/exploration.py')}
    config = manifest()
    return dict(id=key, profile='explore', origin=origin, package=package,
                revision=revision, commit=revision, build=config['build'], manifest=config,
                operator_sha256=sha(canonical(operator)), retest_of=None, phase='等待设备',
                cleanup='not_created', error='', artifacts={})


def enrollment(root):
    """Only carry the pinned workbench device binding across the task boundary."""
    try:
        require(not (root/'exploration').is_symlink(), BINDING)
        path = queue.source(root) / 'task.json'
        require(not path.is_symlink(), BINDING)
        original = read(path)
        base = queue.report.BASE
        require(original['commit'] == base['commit'] and original['manifest']['build'] == base['build']
                and original['status'] == 'completed' and original['exit_code'] == 0
                and original['cleanup'] == 'confirmed' and original['artifacts'] == base['sha256']
                and re.fullmatch('[0-9a-f]{64}', original['device_key']), BINDING)
        return original['device_key'], {k: original['target'][k] for k in ('model', 'sdk')}
    except (KeyError, OSError, TypeError, ValueError, RuntimeError):
        raise RuntimeError(BINDING) from None


def _run(folder, serial, lease, *, capture_mode=None):
    # Keep the lease across exec and parent exit. No model configuration, flow files or
    # operator-supplied Python path are passed to the explorer.
    allowed = ('PATH', 'HOME', 'LANG', 'LC_ALL', 'TMPDIR', 'AT01_MODEL', 'AT01_ADB',
               'AT01_APPIUM_PORT', 'ANDROID_HOME', 'ANDROID_SDK_ROOT', 'ADB_SERVER_SOCKET')
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    env['ANDROID_SERIAL'] = serial
    if capture_mode is not None:
        require(capture_mode == 'paired-v1', CHANGED)
        # CLI --explore-only must never fall back to the shared Appium (4723).
        env['AT01_APPIUM_PORT'] = '14723'
        env['ATW_CAPTURE_MODE'] = capture_mode
    with (folder/'worker.log').open('xb') as log:
        process = subprocess.run(
            [sys.executable, '-B', '-E', '-S', '-m', 'workbench.blind.worker',
             str(folder.resolve()), str(os.getpid())],
            cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            pass_fds=(lease.fileno(),), start_new_session=True)
    return process.returncode


def _check(folder, task, *, capture_mode=None):
    # Recompute the sealed submission. A stale queued task cannot silently switch apps.
    expected = dict(key=folder.name, status='queued', exit_code=2, queued=task['queued'],
                    **prepare(folder.name, task['origin'], task['package']))
    if capture_mode is not None:
        require(capture_mode == 'paired-v1', CHANGED)
        expected['capture_mode'] = capture_mode
    path = folder/'submission.json'
    raw = canonical(expected)
    require(not path.is_symlink() and path.read_bytes() == raw and
            task == dict(expected, status='running', started=task['started'],
                         restored=True, submission_sha256=sha(raw)), CHANGED)


def _cleanup(folder, run):
    # Never guess a session id or retry a DELETE with an unknown outcome.
    marker = folder/'session.private.json'
    if marker.is_symlink() or any(s['cleanup'] != 'confirmed' for s in run['sessions']):
        return 'unknown'
    if not marker.exists():
        return 'unknown' if run['sessions'] else 'not_created'
    return 'confirmed' if read(marker).get('closed') is True else 'unknown'


def _reason(exc):
    if type(exc) is RuntimeError and str(exc) in (
            BINDING, CHANGED, MISMATCH, UNCERTAIN, STOP, '未选定唯一在线设备，请核对现有 ADB 连接',
            '无效的应用包名', '设备机型不一致', '目标未安装或版本无法解析', '无法解析启动入口'):
        return str(exc)
    if isinstance(exc, FileNotFoundError):
        return '缺少本机运行文件，请检查安卓工具和工作台安装包'
    if isinstance(exc, subprocess.TimeoutExpired):
        return '设备检查超时，未重发操作'
    return '通用探索中断，请核对本机运行记录'


def _result(folder, task, run):
    if task['cleanup'] == 'unknown':
        return 'blocked', 2, UNCERTAIN
    if (folder/'stop').exists():
        return 'stopped', 2, STOP
    if task['worker_exit'] or run.get('error'):
        code = run.get('capture_code')
        if (task['worker_exit'] == 2 and isinstance(code, str) and code in CAPTURE_REASONS
                and run.get('error') == run.get('end') == CAPTURE_REASONS[code]):
            return 'blocked', 2, run['error']
        return 'blocked', 2, '探索进程中断，请核对设备和本机自动化服务'
    if (task['cleanup'] != 'confirmed' or not run['sessions'] or not run['frames']
            or not run['actions'] or not run['states'] or not run.get('plan_sha256')):
        return 'blocked', 2, '未取得可探索的目标页面或完整证据'
    summary = stats(run)
    if summary['failed']:
        return 'failed', 1, '复测观察与冻结预期不一致'
    if not summary['minimum_met']:
        return 'insufficient', 2, '导航复测未达到数量或深度条件'
    return 'completed', 0, ''


def execute_exploration(folder, task, lease, *, capture_mode=None):
    """The caller holds device.lock. Only the subprocess creates or deletes a session."""
    try:
        _check(folder, task, capture_mode=capture_mode)
        require({p.name for p in folder.iterdir()} <= {'submission.json', 'task.json', 'stop'},
                CHANGED)
    except Exception:
        # Preserve any pre-existing evidence. Never connect or render from untrusted inputs.
        task.update(status='blocked', exit_code=2, error=CHANGED, ended=now(),
                    phase='受阻', artifacts={})
        if os.path.lexists(folder/'session.private.json'):
            task.update(cleanup='unknown', error=UNCERTAIN)
        put(folder/'task.json', task)
        return task
    run = blank()
    try:
        require(not (folder/'stop').exists(), STOP)
        binding, expected = enrollment(folder.parents[1])
        serial, target = identify(task['package'])
        require(sha(serial.encode()) == binding and expected.items() <= target.items()
                and target['package'] == task['package'], MISMATCH)
        require(not (folder/'stop').exists(), STOP)
        task.update(device_key=binding, target=target, phase='启动探索', cleanup='unknown')
        put(folder/'run.json', run)
        put(folder/'task.json', task)
        try:
            options = {} if capture_mode is None else dict(capture_mode=capture_mode)
            code = _run(folder, serial, lease, **options)
        except FileNotFoundError:
            if not os.path.lexists(folder/'session.private.json'):
                task['cleanup'] = 'not_created'
            raise
        result_data = read(folder/'run.json')
        require(isinstance(result_data, dict) and run.keys() <= result_data.keys(), CHANGED)
        run = result_data
        unchanged = read(folder/'task.json') == task
        task['cleanup'] = _cleanup(folder, run)
        task['worker_exit'] = code
        current = prepare(folder.name, task['origin'], task['package'])
        require(unchanged and all(task[k] == current[k] for k in
                ('operator_sha256', 'revision', 'manifest')), CHANGED)
        result = _result(folder, task, run)
    except Exception as exc:
        error = UNCERTAIN if task.get('cleanup') == 'unknown' else _reason(exc)
        result = ('stopped' if error == STOP else 'blocked', 2, error)

    status, code, error = result
    task.update(status=status, exit_code=code, error=error, ended=now(),
                phase={'blocked':'受阻', 'stopped':'已停止'}.get(status, run['phase']))
    task.setdefault('target', dict(package=task['package'], model='未连接', app_version='未读取'))
    # Do not rewrite a partial trace produced by an interrupted worker.
    if not os.path.lexists(folder/'run.json'):
        run['end'] = error
        put(folder/'run.json', run)
    try:
        report(folder, task, run)
        if status in ('completed', 'insufficient', 'failed'):
            # Keep the UI in running state until the on-disk independent cross-check returns.
            put(folder/'task.json', dict(task, checking=True))
            verify(folder)
    except Exception:
        task.update(status='blocked', phase='受阻', exit_code=2, artifacts={},
                    error=UNCERTAIN if task['cleanup'] == 'unknown' else '证据导出或复核失败')
        task.pop('summary', None)
    put(folder/'task.json', task)
    return task
