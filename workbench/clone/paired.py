"""A sealed pair of physical runs. Called only by queue.work under its device lease."""
from pathlib import Path
import re
import secrets
import subprocess
import time

from ..blind.common import canonical, put, read, require, sha
from ..blind.device import Phone, identify, release
from . import lifecycle, queue, report, verify
from .fixture import Fixture
from .paired_port import PairedPort
from .port import HOST

ROOT = Path(__file__).resolve().parents[2]
APK = ROOT / 'fixtures/clone_probe/clone-probe.apk'
STAGES = ('first', 'replay')
VERSION = report.CONTRACT['operator']['version']


def prepare():
    digest_file = APK.with_suffix('.apk.sha256')
    require(not APK.is_symlink() and not digest_file.is_symlink()
            and APK.is_file() and digest_file.is_file(), '缺少工作台测试包')
    digest = digest_file.read_text('ascii').strip()
    require(re.fullmatch('[0-9a-f]{64}', digest) and sha(APK.read_bytes()) == digest,
            '测试包摘要不符')
    source = ROOT / 'SOURCE_COMMIT'
    revision = source.read_text('ascii').strip() if source.exists() else 'checkout'
    require(revision == 'checkout' or re.fullmatch('[0-9a-f]{40}', revision), '版本标识不符')
    operator = {p.name: sha(p.read_bytes()) for p in
                (ROOT / 'workbench' / name for name in ('console.py', 'console.html', '__main__.py'))}
    return dict(profile='paired', version=VERSION, revision=revision, build=queue.build(),
                operator_sha256=sha(canonical(operator)), apk_sha256=digest)


def explain(exc):
    if isinstance(exc, FileNotFoundError):
        return '缺少本机运行文件，请检查安卓工具和工作台安装包'
    if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)):
        return '设备或本机会话请求超时，未重发操作'
    if isinstance(exc, ConnectionError):
        return '无法连接本机自动化服务，请核对服务状态'
    if isinstance(exc, lifecycle.Blocked):
        return str(exc)
    if type(exc) is RuntimeError and str(exc) in (
            '设备或版本与原任务不符', '设备或独立会话核对失败', '运行文件已更改', '任务停止或超时',
            '清理或还原未确认', '测试包摘要不符', '证据复核失败', '任务运行目标不符',
            '未选定唯一在线设备，请核对现有 ADB 连接', 'Appium 未就绪', '执行计划不一致'):
        return str(exc)
    return '工作台校验或执行中断，请核对本地证据'


def program():
    return verify.plan([lifecycle._case(i, paired=True) for i in range(len(lifecycle.OPS))])


def submission(task, folder):
    data = (folder/'submission.json').read_bytes()
    require(sha(data) == task['submission_sha256'] and task['origin'] in ('console','cli')
            and (task['origin'] != 'console' or re.fullmatch('ui-[0-9a-f]{16}', task['key'])),
            '提交回执不一致')
    receipt = read(folder/'submission.json')
    require(receipt['status'] == 'queued' and receipt['exit_code'] == 2
            and all(receipt[k] == task[k] for k in ('key', 'queued', 'version', 'build',
                'origin', 'profile', 'operator_sha256', 'revision', 'apk_sha256')), '排队版本变化')


def _pinned(task, folder):
    submission(task, folder)
    require(prepare().items() <= task.items(), '运行文件已更改')
    require(sha((folder/'frozen.json').read_bytes()) == task['plan_sha256']
            and read(folder/'frozen.json') == program(), '执行计划不一致')


def enrollment(root):
    """Read only the operator's original device binding. Never import historical grades."""
    try:
        ref = queue.source(root)
        require(not (ref/'task.json').is_symlink(), '绑定记录类型错误')
        original = read(ref/'task.json')
        require(original['commit'] == report.BASE['commit']
                and original['manifest']['build'] == report.BASE['build']
                and original['status'] == 'completed' and original['cleanup'] == 'confirmed'
                and original['exit_code'] == 0 and original['artifacts'] == report.BASE['sha256']
                and re.fullmatch('[0-9a-f]{64}', original['device_key'])
                and report.CONTRACT['target'].items() <= original['target'].items(), '绑定记录不符')
        return original['device_key'], original['target']
    except (OSError, KeyError, ValueError, TypeError, RuntimeError):
        raise lifecycle.Blocked('缺少原工作台设备绑定或记录不一致，未连接设备') from None


def _device(task, root):
    enrolled, expected = enrollment(root)
    serial, target = identify(HOST)
    require(sha(serial.encode()) == enrolled and target == expected
            and report.CONTRACT['target'].items() <= target.items(), '设备或版本与原任务不符')
    require(task.setdefault('device_key', enrolled) == enrolled, '设备或版本与原任务不符')
    return serial, target


def _round(folder, task, capture, sessions, progress, baseline):
    stage = task['phase']
    serial, target = _device(task, folder.parents[1])
    phase = folder / stage
    phase.mkdir(mode=0o700)
    deadline = time.monotonic() + queue.LIMITS['max_seconds']

    def guard():
        # Phone.connect re-runs identify. Reject a serial switch before its session POST.
        require(not phone.serial or phone.serial == serial, '设备或版本与原任务不符')
        require(not (folder/'stop').exists() and time.monotonic() < deadline, '任务停止或超时')

    def update(step, state):
        states = progress['steps'][stage]
        states[step] = state
        progress['counts'][stage] = sum(value == 'passed' for value in states.values())
        progress.update(stage=stage, step=step, state=state, frames=len(capture.frames))
        put(folder/'progress.json', progress)

    phone = Phone(phase, guard)
    capture.phone = phone
    fixture = Fixture(phone, APK, task['apk_sha256'])
    record = dict(stage=stage, token='ATW'+secrets.token_hex(8), cleanup='unknown',
                  build=task['build'], device_key=task['device_key'], plan_sha256=task['plan_sha256'],
                  key=task['key'], fixture=fixture.receipt)
    task.update(cleanup='unknown', restored=False)
    put(folder/'task.json', task)
    ui_clean = True
    port = None
    try:
        info = phone.connect(target)
        record['alias'] = info['session_alias']
        require(phone.serial == serial and not any(
            s['alias'] == record['alias'] or s['token'] == record['token'] for s in sessions),
            '设备或独立会话核对失败')
        sessions.append(record)
        put(folder/'sessions.json', sessions)
        fixture.absent()
        host = fixture.receipt.get('host_uid')
        if (type(host) is not int or host <= 0 or any(
                s['fixture'].get('host_uid') != host for s in sessions)):
            raise lifecycle.Blocked('两轮当前用户或宿主身份变化，未激活或安装')
        ui_clean = False
        phone.action('activate', '/execute/sync',
                     {'script':'mobile: activateApp', 'args':[{'appId': HOST}]})

        def note_install():
            # Retain both copies before the first fixture activation. This
            # identifies an installation, never grants ownership on restart.
            fingerprint = fixture.receipt.get('installation_sha256')
            require(isinstance(fingerprint, str) and re.fullmatch('[0-9a-f]{64}', fingerprint)
                    and fixture.owned and not fixture.uncertain
                    and fixture.receipt.get('installed') is True
                    and fixture.receipt.get('uid_verified') is True, '未确认本轮安装身份')
            put(phase/'fixture.json', fixture.receipt)
            put(folder/'sessions.json', sessions)
            require(all(s is record or s['fixture']['installation_sha256'] != fingerprint
                        for s in sessions), '两轮安装身份重复')

        port = PairedPort(phone, capture, fixture)
        port.note_install = note_install
        port.required_baseline = baseline
        rows = lifecycle.run(port, record['token'], progress=update)
        completed = bool(rows[-1]['first'] and rows[-1]['first']['passed'])
        put(phase/'chain.json', rows)
        ui_clean = completed and not (port.dirty or port.input_dirty)
        if not ui_clean and not port.dirty and not port.input_dirty and not rows[3]['first']:
            try:
                ui_clean = port.restore_before_create()
            except Exception:
                ui_clean = False
        put(phase/'witnesses.json', port.witnesses)
        put(phase/'picker.json', port.picker_proofs)
        record['clone_name'] = getattr(port, 'clone_name', None)
        return rows, (getattr(port, 'inventory', None), getattr(port, 'original', None),
                      getattr(port, 'initial_tasks', None))
    finally:
        try:
            if ui_clean and fixture.owned and not fixture.uncertain:
                fixture.remove()
        finally:
            try:
                record['cleanup'] = release(phase)
            finally:
                established = ('alias' in record or bool(phone.route)
                               or bool(phone.details.get('session_alias')))
                if record['cleanup'] != 'confirmed' and (established or record['cleanup'] != 'not_created'):
                    record['cleanup'] = 'unknown'
                record['restored'] = (record['cleanup'] != 'unknown' and ui_clean
                                      and not fixture.owned and not fixture.uncertain)
                task.update(restored=record['restored'], cleanup=record['cleanup'])
                put(phase/'fixture.json', fixture.receipt)
                put(folder/'sessions.json', sessions)
                put(folder/'task.json', task)


def _incomplete(folder, progress, stage, row, obs, reason):
    """An observed home screen alone cannot certify removal or a closed session."""
    if row[obs] and row[obs]['passed']:
        row[obs].update(passed=False, actual=reason)
        row.update(status='blocked', reason=reason)
        progress['steps'][stage]['L11'] = 'blocked'
        progress['counts'][stage] = sum(s == 'passed' for s in progress['steps'][stage].values())
        progress.update(stage=stage, step='L11', state='blocked')
        put(folder/'progress.json', progress)


def execute_pair(folder, task):
    from .pair_verify import check
    capture = queue.Capture(folder)
    sessions, baseline, combined = [], None, None
    progress = dict(counts={s:0 for s in STAGES}, steps={s:{} for s in STAGES}, frames=0)
    task['plan_sha256'] = queue.frozen(folder/'frozen.json', program())
    put(folder/'sessions.json', [])
    put(folder/'frames.json', [])
    for stage in STAGES:
        task.update(phase=stage)
        put(folder/'task.json', task)
        try:
            _pinned(task, folder)
            rows, baseline = _round(folder, task, capture, sessions, progress, baseline)
        except Exception as exc:
            # Keep inspectable reports on a missing device or interrupted cleanup.
            path = folder / stage / 'chain.json'
            rows = read(path) if path.is_file() else [lifecycle._case(i, paired=True) for i in range(11)]
            if not path.is_file():
                for row in rows:
                    row['reason'] = explain(exc)
            task['error'] = explain(exc)
        if not task.get('error'):
            try:
                require(task['cleanup'] == 'confirmed' and task['restored'], '清理或还原未确认')
                _pinned(task, folder)
            except Exception as exc:
                task['error'] = explain(exc)
        if task.get('error'):
            _incomplete(folder, progress, stage, rows[-1], 'first', task['error'])
        combined = rows if combined is None else queue.merge(combined, rows)
        report.export(folder, HOST, combined)
        index = dict(profile='paired', key=task['key'], build=task['build'],
                     origin=task['origin'], submission_sha256=task['submission_sha256'],
                     plan_sha256=task['plan_sha256'], apk_sha256=task['apk_sha256'],
                     bindings=[b for s in STAGES for b in queue.bindings(combined, s)],
                     files={str(p.relative_to(folder)): sha(p.read_bytes())
                            for s in STAGES for p in (folder/s).glob('*.json')},
                     frames=sha((folder/'frames.json').read_bytes()),
                     sessions=sha((folder/'sessions.json').read_bytes()))
        put(folder/'evidence.json', index)
        if task.get('error'):
            return 2
        for row in rows:
            if not row['first'] or not row['first']['passed']:
                task['error'] = row['reason']
                return 1 if any(r['status'] == 'failed' for r in rows) else 2
    try:
        check(folder, running=True)
    except Exception:
        task['error'] = '证据复核失败'
        _incomplete(folder, progress, 'replay', combined[-1], 'replay', task['error'])
        report.export(folder, HOST, combined)
        return 2
    return 0
