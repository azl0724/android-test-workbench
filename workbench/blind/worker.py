"""One task per subprocess. Owns at most one live driver at a time."""
import os
import signal
import sys
from pathlib import Path
from .common import audit, manifest, put, read, require, sha
from .device import CAPTURE_REASONS, Phone, OutsideTarget, release, now
from .engine import Engine, Stopped, seal, load_sealed
from .screen import interpret, navigation_view


def check_capture_mode(task):
    mode = os.environ.get('ATW_CAPTURE_MODE')
    if mode is None and 'capture_mode' not in task:
        return
    require(mode == task.get('capture_mode') == 'paired-v1'
            and task.get('profile') == 'explore' and task.get('origin') == 'console',
            '设备采集模式与任务范围不一致')


def execute(folder, owner):
    persist = audit(folder)
    task = read(folder/'task.json')
    run = read(folder/'run.json')
    expected = task['target']
    stop = folder/'stop'
    def guard():
        if stop.exists() or os.getppid() != owner:
            raise Stopped()
        check_capture_mode(task)
    def on_stop(*_):
        stop.touch(exist_ok=True)
    signal.signal(signal.SIGTERM,on_stop)

    def phase(name, plan=None):
        guard()
        reader = navigation_view if task.get('profile') == 'explore' else interpret
        phone = Phone(folder, guard, interpreter=reader)
        run['phase'] = name
        put(folder/'run.json', run)
        session = {'phase':name,'at':now(),'cleanup':'unknown'}
        try:
            connected = phone.connect(expected)
            session['alias'] = connected['session_alias']
            require(all(s['alias']!=session['alias'] for s in run['sessions']), '重复会话')
            run['sessions'].append(session)
            put(folder/'run.json',run)
            persist()
            engine = Engine(folder, run, phone, guard)
            if plan is None:
                engine.discover()
            else:
                engine.replay(plan)
        finally:
            session['cleanup'] = release(folder)
            put(folder/'run.json',run)
        require(session['cleanup']=='confirmed', '未确认会话清理')

    try:
        check_capture_mode(task)
        require(manifest()==task['manifest'],'程序或策略变更')
        persist()
        if not task['retest_of']:
            phase('自主探索')
            guard()
            seal(folder,run,expected)
        plan = load_sealed(folder,run['plan_sha256'])
        require(plan['target']==expected, '目标发生变化')
        if any(t['runnable'] for t in plan['cases']):
            phase('独立复测',plan)
        guard()
        load_sealed(folder,run['plan_sha256'])
        require(manifest()==task['manifest'], '运行中代码发生变化')
        run['phase']='完成'
        return 0
    except OutsideTarget as exc:
        reason = CAPTURE_REASONS[exc.code]
        run.update(phase='受阻', end=reason, error=reason, capture_code=exc.code)
        return 2
    except Stopped:
        run.update(phase='已停止', error='收到停止信号')
        return 2
    except Exception as ex:
        message = type(ex).__name__
        if task.get('profile') != 'explore':
            message += ' · ' + str(ex)[:400]
        run.update(phase='失败', error=message)
        return 1
    finally:
        retry_log = folder/'observation-retries.json'
        if task.get('profile') == 'explore' and retry_log.is_file() and not retry_log.is_symlink():
            run['observation_retries_sha256'] = sha(retry_log.read_bytes())
        persist()
        put(folder/'run.json',run)


if __name__ == '__main__':
    sys.exit(execute(Path(sys.argv[1]), int(sys.argv[2])))
