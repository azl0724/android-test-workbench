"""One local queue for read-only discovery and paired Clone App runs."""
import argparse
from contextlib import contextmanager
import fcntl
import io
from datetime import datetime
from hashlib import sha256
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import secrets
import stat
import threading
import webbrowser
import zipfile

from .clone import queue

KEY = r'[A-Za-z0-9_-]{1,64}'
EXPLORE = r'ex-[0-9a-f]{16}'
EXPLORE_TERMINAL = ('completed', 'failed', 'insufficient', 'blocked', 'stopped')
OWN = r'(?:ui|ex)-[0-9a-f]{16}'
PACKAGE = r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+'
DISCOVERY_EXPORTS = ('report.html', 'features.xlsx', 'cases.json')
FRAME = r'frame-[0-9]{5}'
EXPORTS = {
    'report.html': 'text/html; charset=utf-8',
    'features.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    **{name + '.json': 'application/json' for name in ('cases', 'frames', 'sessions', 'evidence')},
}
FIELDS = ('phase', 'status', 'queued', 'started', 'ended', 'restored', 'cleanup',
          'build', 'apk_sha256', 'revision', 'profile', 'origin', 'exit_code')


@contextmanager
def directory_fd(name, parent=None, *, create=False):
    if create:
        try:
            os.mkdir(name, 0o700, dir_fd=parent)
        except FileExistsError:
            pass
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=parent)
    try:
        if create:
            info = os.fstat(fd)
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise ValueError('导出目录需要当前用户独占')
        yield fd
    finally:
        os.close(fd)


def read_file(folder, name):
    # Open each component without following links, including during rotation.
    with directory_fd(folder.parent) as parent, directory_fd(folder.name, parent) as directory:
        return read_at(directory, name)


def read_at(directory, name):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError('非法文件')
        return stream.read()


def record(folder, name):
    try:
        data = json.loads(read_file(folder, name))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {}


TERMINAL = ('verified', 'failed', 'blocked')
CONSENT = 'deputy-consent.json'


def opted_in(folder, task):
    try:
        return task.get('key') == folder.name and queue.matches_review(task, read_file(folder, CONSENT))
    except (OSError, ValueError):
        return False


def checked_receipt(folder, active):
    path = folder / 'deputy.json'
    if not path.exists() and not path.is_symlink():
        return {}
    receipt = record(folder, 'deputy.json')
    status = receipt.get('status')
    if status == 'completed':
        from .clone import deputy
        if deputy.verify(folder) == 0 and record(folder, 'deputy.json') == receipt:
            return receipt
    elif status in ('pending', 'running'):
        return dict(status=status if active else 'unknown')
    elif status in ('blocked', 'unknown'):
        return {k: receipt[k] for k in ('status', 'error', 'http_status', 'started', 'ended',
                                        'assignment', 'elapsed_ms') if k in receipt}
    return dict(status='invalid')


def metric(value, limit=10**8):
    return value if type(value) is int and 0 <= value <= limit else None


def run_summary(task, progress, *, run=None, receipt=None, consent=False, cases=None, minimum_met=False):
    """Build a download from fixed labels and counts only. Never copy task text."""
    from .blind.device import CAPTURE_REASONS
    from .blind.engine import feature_rows
    from .blind.report import launch_metrics

    explore = run is not None
    outcomes = ({'completed': '导航达标', 'failed': '导航复测失败',
                 'insufficient': '导航证据不足', 'stopped': '已停止'} if explore else
                {'verified': '原记录已验证', 'failed': '任务失败'})
    outcomes['blocked'] = '受阻或证据不足'
    status = task.get('status')
    if not isinstance(status, str) or status not in outcomes:
        return None
    elapsed = None
    try:
        delta = datetime.fromisoformat(task['ended']) - datetime.fromisoformat(task['started'])
        elapsed = metric(round(delta.total_seconds() * 1000), 10**12)
    except (KeyError, TypeError, ValueError):
        pass
    summary = {'任务': {'模式': '通用探索' if explore else '双轮配对',
                      '运行结果': outcomes[status], '运行毫秒': elapsed,
                      '费用': None, '人工干预次数': None}}
    issues = {'已证实缺陷数': None}
    if explore:
        if task.get('capture_mode') == 'paired-v1':
            summary['任务']['capture_mode'] = 'paired-v1'
            if task.get('confirmed_abort') is True:
                summary['任务']['清理核验'] = '原任务建会失败，应用未启动。已独立核验无残留，原受阻结论保留。'
        if status == 'completed' and not (minimum_met and not progress['failed']
                and task.get('cleanup') == 'confirmed' and metric(task.get('exit_code')) == 0):
            summary['任务']['运行结果'] = '导航记录待核对'
        if not run:
            summary['导航覆盖'] = {'可用记录': '缺失'}
        else:
            rows = feature_rows(run)
            covered = sum(r['status'] in ('observed', 'cycle', 'unchanged') for r in rows)
            code = run.get('capture_code')
            if isinstance(code, str) and code in CAPTURE_REASONS:
                issues['采集异常'] = CAPTURE_REASONS[code]
            summary['导航覆盖'] = {
                '已探索入口': covered, '发现入口': len(rows),
                '入口覆盖率': f'{covered/len(rows):.1%}' if rows else None,
                '复测一致占全部入口': f"{progress['matched']/len(rows):.1%}" if rows else None,
                '最深层级': metric(progress['depth']), '复测一致': progress['matched'],
                '未覆盖（含受阻）': progress['uncovered']}
            if status == 'blocked' and (observed := launch_metrics(run)):
                summary['首屏采样诊断（未点击，不计覆盖）'] = observed
            issues.update({'导航复测差异': progress['failed'],
                           '探索受阻': sum(r['status'] == 'blocked' for r in rows),
                           '复测受阻': sum(r.get('replay', {}).get('status') == 'blocked'
                                      for r in rows)})
        issues['业务判断'] = '未验证，导航差异需另行核查'
        summary['模型复核'] = {'状态': '探索不调用模型'}
    else:
        from .clone.assessment import STEPS
        # A progress file is an unsealed hint. Cross-check explicit observations
        # before reporting a business pass or a suspected defect.
        rows = {r['id']: r for r in cases if isinstance(r, dict) and r.get('id') in STEPS
                } if isinstance(cases, list) else {}
        complete = len(rows) == len(STEPS) == len(cases or [])
        failure = False
        for stage, title in [('first', '首轮'), ('replay', '独立复测')]:
            steps = (progress.get('steps') or {}).get(stage)
            steps = steps if isinstance(steps, dict) else {}
            states = [steps.get(k) for k in STEPS if steps.get(k) in ('passed', 'blocked', 'failed')]
            complete &= (len(steps) == len(STEPS) == states.count('passed')
                         and metric(progress['counts'][stage]) == len(STEPS))
            for key in STEPS:
                row = rows.get(key, {})
                observation = row.get(stage)
                passed = observation.get('passed') if isinstance(observation, dict) else None
                complete &= row.get('status') == 'verified' and passed is True
                failure |= (steps.get(key) == 'failed' and row.get('status') == 'failed'
                            and passed is False)
            summary[title] = {'计划步骤': 11, '通过': states.count('passed') if states else None,
                              '失败': states.count('failed') if states else None,
                              '受阻': states.count('blocked') if states else None,
                              '首个异常步骤': next((k for k in STEPS
                                                  if steps.get(k) in ('failed', 'blocked')), None)}
        failed = status == 'failed' and metric(task.get('exit_code')) == 1 and failure
        verified = (status == 'verified' and metric(task.get('exit_code')) == 0 and complete
                    and task.get('cleanup') == 'confirmed' and task.get('restored') is True
                    and progress.get('state') == 'passed')
        if status == 'verified' and not verified:
            summary['任务']['运行结果'] = '双轮记录待核对'
        issues['业务判断'] = ('明确断言失败，疑似缺陷待核实' if failed else
                          '双轮通过' if verified else '证据不足，无法判定')
        d = receipt or {}
        states = {'pending': '待复核', 'running': '复核中', 'completed': '已返回',
                  'blocked': '复核受阻', 'invalid': '回执无效', 'unknown': '调用结果未知'}
        review = {'状态': states.get(d.get('status'), '暂无回执' if consent else '未启用')}
        review['耗时毫秒'] = metric(d.get('elapsed_ms'))
        if d.get('status') == 'completed':
            checks = {'consistent': '一致', 'unreconciled': '分项与总量不符'}
            review['用量核对'] = checks.get(d.get('usage_check'), '未知')
            for key, title in [('prompt', '输入'), ('completion', '输出'), ('cache_read', '缓存读'),
                               ('cache_write', '缓存写'), ('total', '总计')]:
                review[title + ' token'] = metric(d.get('usage', {}).get(key + '_tokens'))
        summary['模型复核'] = review
    summary['问题'] = issues
    return summary


def exploration_snapshot(folder, task, *, run=None, directory=None):
    from .blind.report import stats
    if not (re.fullmatch(EXPLORE, folder.name) and task.get('origin') == 'console'
            and task.get('id') == folder.name and re.fullmatch(PACKAGE, task.get('package') or '')):
        return None
    result = {k: task.get(k) for k in FIELDS}
    if 'capture_mode' in task:
        if task['capture_mode'] != 'paired-v1':
            return None
        result['capture_mode'] = 'paired-v1'
        if queue.confirmed_abort(folder, task):
            result['confirmed_abort'] = True
    if run is None:
        if task.get('status') in ('running', 'queued'):
            run = record(folder, 'run.json')
        else:
            try:
                raw = read_file(folder, 'run.json')
                run = checked_run(raw, task)
            except (ValueError, OSError, KeyError, TypeError):
                run = {}
    # No client needs raw labels, device IDs, selectors or session keys to poll progress.
    counts = {}
    try:
        if run:
            counts = stats(run)
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    checking = bool(task.get('checking'))
    if checking:
        result.update(status='running', phase='核对证据', exit_code=None)
    elif result['status'] == 'running':
        result['phase'] = run.get('phase') or result['phase']
    progress = {k: counts.get(k, 0) for k in ('pages', 'states', 'actions', 'depth', 'failed', 'uncovered')}
    progress.update(matched=counts.get('passed', 0), end=counts.get('end', ''),
                    entries=sum(progress[k] for k in ('failed', 'uncovered')) + counts.get('passed', 0))
    names = set(os.listdir(folder if directory is None else directory))
    frames = [f['name'] for f in run.get('frames', []) if isinstance(f, dict)
              and re.fullmatch('frame-[0-9]{4,6}', f.get('name', ''))
              and all(f['name'] + ext in names for ext in ('.png', '.xml'))]
    artifacts = [n for n in DISCOVERY_EXPORTS if n in names and n in task.get('artifacts', {})
                 and result['status'] in EXPLORE_TERMINAL]
    return dict(result, key=folder.name, package=task['package'], checking=checking,
                run_summary=run_summary(result, progress, run=run, minimum_met=counts.get('minimum_met')),
                progress=progress, frames=frames, artifacts=artifacts,
                error=task.get('error') or '', review_consent=False, deputy={})


def snapshot(folder, active=False):
    key = folder.name
    if not re.fullmatch(KEY, key) or folder.parent.is_symlink() or folder.is_symlink():
        return None
    task = record(folder, 'task.json')
    if task.get('profile') == 'explore' and task.get('key') == key:
        return exploration_snapshot(folder, task)
    if task.get('profile') != 'paired' or task.get('key') != key:
        return None
    result = {k: task.get(k) for k in FIELDS}
    progress = record(folder, 'progress.json')
    counts = progress.get('counts')
    if not isinstance(counts, dict):
        counts = {}
    steps = progress.get('steps')
    progress = {k: progress.get(k) for k in ('stage', 'step', 'state', 'frames')}
    if isinstance(steps, dict):
        progress['steps'] = steps
    progress['counts'] = {k: counts.get(k, 0) for k in ('first', 'replay')}
    error = str(task.get('error') or '')
    if error and not re.fullmatch(r'[\u3400-\u9fff，。、 ]{1,96}|Appium 未就绪|未选定唯一在线设备，请核对现有 ADB 连接|[A-Za-z]{1,48}(?:Error|Exception)', error):
        error = '执行异常，详情请在本机核对'
    names = set(os.listdir(folder)) if not folder.is_symlink() else set()
    frames = sorted(n[:-4] for n in names if re.fullmatch(FRAME + r'\.png', n)
                    and n[:-4] + '.xml' in names)
    receipt = checked_receipt(folder, active) if task.get('status') in TERMINAL else {}
    if task.get('restored') is False and task.get('status') == 'blocked':
        result['activation_only'] = queue.idle_evidence.no_change(folder)
        if task.get('cleanup') == 'unknown' and task.get('version') == '0.3.0-preview.11':
            result['reconciled'] = queue.idle_evidence.reconciled(folder)
    consent = opted_in(folder, task)
    cases = record(folder, 'cases.json').get('cases') if task.get('status') in ('verified','failed') else None
    return dict(result, deputy=receipt, review_consent=consent,
                run_summary=run_summary(result, progress, receipt=receipt, consent=consent, cases=cases),
                key=key, progress=progress, error=error, frames=frames,
                artifacts=[n for n in EXPORTS if n in names and task.get('status') not in ('queued','running')])


SUMMARY = 'run-summary.json'
BUNDLE = 'reports.zip'


def summary_bytes(row):
    return (json.dumps(row['run_summary'], ensure_ascii=False, indent=2) + '\n').encode()


def checked_run(raw, task):
    if sha256(raw).hexdigest() != task['artifacts']['run.json']:
        raise ValueError
    run = json.loads(raw)
    if not isinstance(run, dict) or not run:
        raise ValueError
    return run


def export_summary(folder, source, *, require_run):
    ledger = read_at(source, 'task.json')
    task = json.loads(ledger)
    if (task['profile'] != 'explore' or task['key'] != folder.name
            or task.get('checking', False) is not False or task.get('active', False) is not False):
        raise ValueError
    datetime.fromisoformat(task['ended'])
    run = {}
    if require_run or 'run.json' in task.get('artifacts', {}):
        run = checked_run(read_at(source, 'run.json'), task)
    row = exploration_snapshot(folder, task, run=run, directory=source)
    if not row or not row['run_summary'] or read_at(source, 'task.json') != ledger:
        raise ValueError
    return ledger, task, summary_bytes(row)


def bundle_bytes(folder, source):
    ledger, task, summary = export_summary(folder, source, require_run=True)

    def verified(name):
        data = read_at(source, name)
        if not data or sha256(data).hexdigest() != task['artifacts'][name]:
            raise ValueError
        return data

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        # Fixed order, timestamp and stored bytes make repeated saves comparable.
        for name in DISCOVERY_EXPORTS:
            archive.writestr(zipfile.ZipInfo(name), verified(name))
        archive.writestr(zipfile.ZipInfo(SUMMARY), summary)
    if read_at(source, 'task.json') != ledger:
        raise ValueError
    return buffer.getvalue()


def publish_bundle(destination, data):
    def check_existing():
        info = os.stat(BUNDLE, dir_fd=destination, follow_symlinks=False)
        if (info.st_uid != os.geteuid() or info.st_mode & 0o077
                or read_at(destination, BUNDLE) != data):
            raise ValueError

    try:
        check_existing()
    except FileNotFoundError:
        pass
    else:
        return

    # Stage privately on the same filesystem. link() cannot replace a winner.
    temporary = '.' + secrets.token_hex(16) + '.tmp'
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(temporary, flags, 0o600, dir_fd=destination)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(fd)
            staged = os.fstat(fd)
        if staged.st_nlink != 1 or not os.path.samestat(
                staged, os.stat(temporary, dir_fd=destination, follow_symlinks=False)):
            raise ValueError
        try:
            os.link(temporary, BUNDLE, src_dir_fd=destination, dst_dir_fd=destination,
                    follow_symlinks=False)
        except FileExistsError:
            check_existing()
        else:
            if not os.path.samestat(staged, os.stat(BUNDLE, dir_fd=destination, follow_symlinks=False)):
                raise ValueError
    finally:
        os.unlink(temporary, dir_fd=destination)


class Console(ThreadingHTTPServer):
    def __init__(self, root, port=0, *, deepseek=True, explore_only=False):
        self.explore_only = explore_only
        self._queue_options = dict(explore_only=True) if explore_only else {}
        self.capture_mode = os.environ.get('ATW_CAPTURE_MODE') if explore_only is True else None
        if self.capture_mode is not None:
            if self.capture_mode != 'paired-v1':
                raise ValueError('专用采集模式不明')
            self._queue_options['capture_mode'] = self.capture_mode
        self.deepseek = deepseek and not explore_only
        self.root = Path(root).resolve(strict=True)
        lock = self.root / 'device.lock'
        self.folder = self.root / 'clone-v1'
        if lock.is_symlink() or not lock.is_file() or self.folder.is_symlink():
            raise ValueError('请指定保留原 device.lock 的工作台目录')
        self.root_stat = self.root.stat()
        self.token = secrets.token_hex(32)
        self.guard = threading.Lock()
        self.active = None
        # Keep the latest accepted key per package across worker exits and
        # page reloads. Only a normal console can explicitly advance it.
        self.explorations = {}
        self.messages = {}
        self.worker = None
        super().__init__(('127.0.0.1', port), Handler)
        self.host = '127.0.0.1:%d' % self.server_port

    def queue_state(self):
        """Return a blocker and, in exploration-only mode, the eligible FIFO retry."""
        # queue.work repeats this check under both leases. This read-only
        # preflight prevents a known blocker from creating another task.
        try:
            if self.explore_only:
                folder, pending = queue._scan(self.root)
                if folder is None and pending:
                    # Only the head can run. Never append behind a queued pair,
                    # overtake it or use an exploration retry to start it.
                    _, path, task = min(pending)
                    key = path.parent.name
                    if task.get('key') != key or not re.fullmatch(KEY, key):
                        raise ValueError
                    if task.get('profile') == 'explore' and exploration_snapshot(path.parent, task):
                        if self.explorations.get(task['package'], key) != key:
                            return dict(reason='queued', profile='explore', key=key), None
                        return None, key
                    profile = 'paired' if task.get('profile') == 'paired' else 'legacy'
                    return dict(reason='queued', profile=profile, key=key if profile == 'paired' else None), None
            else:
                folder = queue.unresolved(self.root)
            if folder is None:
                return None, None
            task = record(folder, 'task.json')
            if task.get('status') in ('running', 'starting', 'stopping') or task.get('checking'):
                reason = 'running'
            elif (task.get('cleanup') == 'unknown' or
                  (folder.parent == self.folder and not queue.sessions_closed(folder))):
                reason = 'cleanup'
            elif task.get('restored', True) is not True:
                reason = 'restore'
            else:
                reason = 'unknown'
            # Never link an older workspace's task to a same-named console row.
            key = folder.name
            if not re.fullmatch(KEY, key) or task.get('key', task.get('id')) != key:
                key = None
            profile = task.get('profile')
            if folder.parent != self.folder or profile not in ('paired', 'explore'):
                profile, key = 'legacy', None
            return dict(reason=reason, profile=profile, key=key), None
        except Exception:
            return dict(reason='unknown', profile='legacy', key=None), None

    def blocker(self):
        return self.queue_state()[0]

    def tasks(self):
        with self.guard:
            active = self.active
            messages = dict(self.messages)
            explorations = dict(self.explorations)
            blocker, head = (None, None) if active else self.queue_state()
        rows = []
        if self.folder.is_dir() and not self.folder.is_symlink():
            for folder in self.folder.iterdir():
                if folder.is_symlink() or not folder.is_dir():
                    continue
                row = snapshot(folder, folder.name == active)
                if row:
                    key = row['key']
                    if row['profile'] == 'explore' and explorations.get(row['package']) == key:
                        row['this_handoff'] = True
                    row.update(active=key == active, message=messages.get(key, ''),
                               retryable=not active and not blocker and row['status'] == 'queued'
                               and row.get('capture_mode') == self.capture_mode
                               and bool(re.fullmatch(OWN, key))
                               and explorations.get(row.get('package'), key) == key
                               and (not self.explore_only or (key == head and row['profile'] == 'explore')))
                    rows.append(row)
        rows.sort(key=lambda t: t['queued'] or 0, reverse=True)
        data = dict(tasks=rows, active=active, blocker=blocker, deepseek=self.deepseek)
        if self.explore_only:
            data['explore_only'] = True
            if self.capture_mode is not None:
                data['capture_mode'] = self.capture_mode
        return data

    def save_bundle(self, key):
        if not re.fullmatch(EXPLORE, key):
            raise ValueError
        with self.guard, directory_fd(self.root) as root:
            if self.active or not os.path.samestat(self.root_stat, os.fstat(root)):
                raise ValueError
            # Also exclude workers from other consoles without creating a lock.
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open('device.lock', flags, dir_fd=root), 'rb') as lease:
                if not stat.S_ISREG(os.fstat(lease.fileno()).st_mode):
                    raise ValueError
                fcntl.flock(lease, fcntl.LOCK_SH | fcntl.LOCK_NB)
                if (self.blocker() or {}).get('reason') == 'running':
                    raise ValueError
                with directory_fd('clone-v1', root) as tasks, directory_fd(key, tasks) as source:
                    data = bundle_bytes(self.folder / key, source)
                with directory_fd('exports', root, create=True) as exports, \
                        directory_fd(key, exports, create=True) as destination:
                    publish_bundle(destination, data)
                    for parent, name, fd in ((root, 'exports', exports), (exports, key, destination)):
                        if not os.path.samestat(os.fstat(fd), os.stat(name, dir_fd=parent,
                                                                     follow_symlinks=False)):
                            raise ValueError
        return f'exports/{key}/{BUNDLE}'

    def stop_exploration(self, key):
        with self.guard:
            folder = self.folder / key
            row = snapshot(folder)
            if (self.active != key or not row or row['profile'] != 'explore'
                    or row['status'] != 'running' or row['checking']):
                return False
            # Cooperative cancellation. The worker retains the lease until cleanup.
            with (folder / 'stop').open('xb'):
                pass
            return True

    def allows_submission(self, retry, package):
        if not self.explore_only:
            return True
        if retry:
            return package is None and re.fullmatch(EXPLORE, retry) is not None
        return package is not None

    def submit(self, retry, consent=None, *, package=None, previous=None):
        if not self.allows_submission(retry, package):
            return None
        if previous is not None and (self.explore_only or retry or package is None):
            return None
        # An omitted preference uses the server default on new paired tasks only.
        if consent is not None and (type(consent) is not bool or retry or package is not None):
            return None
        if consent and not self.deepseek:
            return None
        with self.guard:
            if self.active or self.folder.is_symlink():
                return None
            # An initial POST has no predecessor. A new round must identify
            # the exact terminal task being replaced, once, under this lock.
            if self.explorations.get(package) != previous:
                return None
            if previous is not None:
                prior = snapshot(self.folder / previous)
                if not prior or prior.get('package') != package or prior['status'] not in EXPLORE_TERMINAL:
                    return None
            blocker, head = self.queue_state()
            if blocker or (self.explore_only and retry != head):
                return None
            if retry:
                if not re.fullmatch(OWN, retry):
                    return None
                key = retry
                row = snapshot(self.folder / key)
                if not row or row.get('capture_mode') != self.capture_mode or row['status'] != 'queued' or (
                        retry.startswith('ex-') != (row['profile'] == 'explore')):
                    return None
                if row['profile'] == 'explore':
                    # Only an explicitly retried, still queued original may run.
                    if self.explorations.setdefault(row['package'], key) != key:
                        return None
            elif package is not None:
                key = 'ex-' + secrets.token_hex(8)
                if consent or (self.folder / key).exists():
                    return None
                try:
                    task = queue.enqueue(self.root, key, profile='explore', origin='console',
                                         package=package, require_idle=True, **self._queue_options)
                except Exception:
                    # A write can succeed before a later error. Fail closed if
                    # the directory was created, even without a client receipt.
                    if (self.folder / key).exists():
                        self.explorations[package] = key
                    raise
                if task is None:
                    return None
                self.explorations[package] = key
            else:
                key = 'ui-' + secrets.token_hex(8)
                if (self.folder / key).exists():
                    return None
                task = queue.enqueue(self.root, key, profile='paired', origin='console', require_idle=True)
                if task is None:
                    return None
                if self.deepseek and consent is not False:
                    policy = queue.review_record(task, automatic=consent is None)
                    queue.frozen(self.folder / key / CONSENT, policy)
            self.active = key
            self.messages.pop(key, None)
            self.worker = threading.Thread(target=self.run_task, args=(key,), daemon=False)
            self.worker.start()
            return key

    def run_task(self, key):
        message = ''
        try:
            task = queue.work(self.root, only=key, **self._queue_options)
        except BlockingIOError:
            message = '工作台锁被占用。确认设备空闲后手动重试。'
        except Exception:
            message = '未能执行，请核对前序任务、清理状态与工作台构建。'
        else:
            # queue.work has released both leases. Review cannot change the task verdict.
            if self.deepseek and not key.startswith('ex-'):
                try:
                    folder = self.folder / key
                    saved = record(folder, 'task.json')
                    if (isinstance(task, dict) and task.get('status') in TERMINAL
                            and opted_in(folder, task) and opted_in(folder, saved)
                            and saved.get('status') == task['status']
                            and not (folder / 'deputy.json').exists()):
                        from .clone import deputy
                        result = deputy.dispatch(folder)
                        if not record(folder, 'deputy.json'):
                            message = '协作未生成回执，未自动重试。'
                        elif result != 0:
                            message = '复核未通过本地校验，未自动重试。'
                except Exception:
                    message = '协作不可用，请核对本机服务。未自动重试。'
        finally:
            with self.guard:
                self.active = None
                if message:
                    self.messages[key] = message


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, data, mime='application/json', download=None, page=False):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(code)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('Referrer-Policy', 'no-referrer')
        policy = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; style-src 'unsafe-inline'; "
        if not page and mime.startswith('text/html'):
            policy += "img-src data:; "
        if page:
            policy += "connect-src 'self'; script-src 'nonce-%s'" % self.server.token
        else:
            policy += "sandbox allow-downloads allow-same-origin"
        self.send_header('Content-Security-Policy', policy)
        if download:
            self.send_header('Content-Disposition', 'attachment; filename="%s"' % download)
        self.end_headers()
        self.wfile.write(data)

    def authorized(self, write=False):
        origin = self.headers.get_all('Origin', [])
        return (self.headers.get_all('Host') == [self.server.host]
                and (origin == ['http://' + self.server.host] or (not write and not origin))
                and self.headers.get('Sec-Fetch-Site', 'none') in ('none', 'same-origin')
                and (not write or self.headers.get_all('X-Console-Token') == [self.server.token]))

    def do_POST(self):
        if not self.authorized(True):
            return self.reply(403, {})
        export = re.fullmatch('/api/export/(' + EXPLORE + ')', self.path)
        if export:
            if (self.headers.get_all('Content-Length', ['0']) != ['0']
                    or 'Transfer-Encoding' in self.headers):
                return self.reply(400, {})
            try:
                path = self.server.save_bundle(export.group(1))
            except Exception:
                return self.reply(409, dict(error='请确认任务已结束、报告完整且保存位置无冲突。'))
            return self.reply(200, dict(path=path))
        retry = re.fullmatch('/api/retry/(' + OWN + ')', self.path)
        stop = re.fullmatch('/api/stop/(' + EXPLORE + ')', self.path)
        explore = self.path == '/api/explore'
        if not (retry or stop or explore or self.path == '/api/start'):
            return self.reply(404, {})
        try:
            lengths = self.headers.get_all('Content-Length', ['0'])
            if len(lengths) != 1 or not re.fullmatch('[0-9]{1,3}', lengths[0]) or 'Transfer-Encoding' in self.headers:
                raise ValueError
            length = int(lengths[0])
            consent = None
            package = None
            previous = self.headers.get_all('X-Explore-Previous', [])
            if previous and (not explore or len(previous) != 1 or not re.fullmatch(EXPLORE, previous[0])):
                raise ValueError
            if explore:
                if not length or self.headers.get_content_type() != 'application/json':
                    raise ValueError
                fields = json.loads(self.rfile.read(length), object_pairs_hook=list)
                if (not isinstance(fields, list) or len(fields) not in (1, 2) or
                        not all(isinstance(pair, tuple) for pair in fields)):
                    raise ValueError
                body = dict(fields)
                # Older pages included an explicit true. Do not accept a refusal,
                # a duplicate key, or any option outside this endpoint's schema.
                if (len(body) != len(fields) or set(body) - {'package', 'consent'}
                        or body.get('consent', True) is not True):
                    raise ValueError
                package = body.get('package')
                if (not isinstance(package, str)
                        or len(package) > 255 or not re.fullmatch(PACKAGE, package)):
                    raise ValueError
            elif length:
                if retry or stop or self.headers.get_content_type() != 'application/json':
                    raise ValueError
                fields = json.loads(self.rfile.read(length), object_pairs_hook=list)
                if fields not in ([('deputyConsent', True)], [('deputyConsent', False)]):
                    raise ValueError
                consent = fields[0][1]
                if type(consent) is not bool:
                    raise ValueError
        except (ValueError, TypeError, RecursionError):
            return self.reply(400, dict(error='请核对包名和请求格式。' if explore else '请核对本次操作选项。'))
        retry_key = retry.group(1) if retry else None
        if not stop and not self.server.allows_submission(retry_key, package):
            return self.reply(403, dict(error='此工作台仅允许通用探索，配对任务只供查看。'))
        if consent and not self.server.deepseek:
            return self.reply(403, dict(error='复核服务未启用。'))
        try:
            if stop:
                if self.server.stop_exploration(stop.group(1)):
                    return self.reply(202, dict(key=stop.group(1), status='stopping'))
                return self.reply(409, dict(error='探索已结束或尚未启动。'))
            options = dict(previous=previous[0]) if previous else {}
            key = self.server.submit(retry_key, consent, package=package, **options)
        except Exception:
            if explore:
                return self.reply(409, dict(error='提交结果未确认，请核对任务历史。', uncertain=True))
            return self.reply(409, dict(error='无法提交，请检查队列锁、工作台目录与测试包。'))
        if not key:
            if explore:
                with self.server.guard:
                    current = self.server.explorations.get(package)
                if current:
                    return self.reply(409, dict(error='本次已提交该应用，请查看任务历史。', key=current))
            return self.reply(409, dict(error='队列受阻或排队状态已变化，请核对前序任务。'))
        self.reply(202, dict(key=key))

    def do_GET(self):
        if not self.authorized():
            return self.reply(403, {})
        if self.path == '/':
            # Render the initial mode before the first paint or API response.
            only = self.server.explore_only
            fields = dict(TOKEN=self.server.token, EXPLORE_ONLY=str(only).lower(),
                          PAIRED=str(not only).lower(), HIDE_PAIR=' hidden' if only else '',
                          HIDE_EXPLORE='' if only else ' hidden',
                          PAIR_LABEL='配对记录（只读）' if only else 'Clone App 双轮',
                          HEADING='探索进度' if only else '链路进度')
            template = Path(__file__).with_suffix('.html').read_text(encoding='utf-8')
            page = re.sub(r'__([A-Z_]+)__', lambda m: fields[m[1]], template)
            return self.reply(200, page.encode(), 'text/html; charset=utf-8', page=True)
        if self.path == '/api/tasks':
            return self.reply(200, self.server.tasks())
        match = re.fullmatch(r'/(files|download)/(' + KEY + r')/([a-z0-9.-]+)', self.path)
        if match:
            mode, key, name = match.groups()
            folder = self.server.folder / key
            try:
                if name == SUMMARY and mode == 'files' and re.fullmatch(EXPLORE, key):
                    with directory_fd(folder.parent) as tasks, directory_fd(key, tasks) as source:
                        _, _, data = export_summary(folder, source, require_run=False)
                    return self.reply(200, data, 'application/json; charset=utf-8')
                row = snapshot(folder)
                mime = EXPORTS.get(name)
                if row and row['profile'] == 'explore':
                    if name in row['artifacts']:
                        data = read_file(folder, name)
                        if sha256(data).hexdigest() != record(folder, 'task.json')['artifacts'].get(name):
                            return self.reply(409, dict(error='报告内容已变化，请核对本地证据。'))
                    elif name.rsplit('.', 1)[0] in row['frames'] and name.endswith(('.png', '.xml')):
                        stem, ext = name.rsplit('.', 1)
                        data = read_file(folder, name)
                        proof = next((f for f in record(folder, 'run.json').get('frames', [])
                                      if f['name'] == stem), {})
                        if sha256(data).hexdigest() != proof.get(ext):
                            return self.reply(409, dict(error='原件内容已变化。'))
                        mime = 'image/png' if ext == 'png' else 'text/plain; charset=utf-8'
                    else:
                        return self.reply(404, {})
                    return self.reply(200, data, mime, name if mode == 'download' else None)
                if row and re.fullmatch(FRAME + r'\.(png|xml)', name) and name[:-4] in row['frames']:
                    mime = 'image/png' if name.endswith('.png') else 'text/plain; charset=utf-8'
                if (row and row['deputy'].get('status') == 'completed'
                        and mode == 'download' and name == 'deputy.json'):
                    data = read_file(folder, name)
                    if json.loads(data) == row['deputy']:
                        return self.reply(200, data, download=name)
                if row and mime:
                    data = read_file(folder, name)
                    return self.reply(200, data, mime, name if mode == 'download' else None)
            except (ValueError, OSError, TypeError, KeyError, AttributeError):
                pass
        self.reply(404, {})


def main(argv=None):
    parser = argparse.ArgumentParser(description='通用探索和 Clone App 双轮测试工作台')
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--no-open', action='store_true')
    parser.add_argument('--explore-only', action='store_true',
                        help='仅允许通用探索，配对记录只读，禁用模型复核')
    parser.add_argument('--deepseek', action=argparse.BooleanOptionalAction,
                        default=os.getenv('ATW_DEEPSEEK', '1') == '1',
                        help='新配对任务默认自动复核一次，可能产生费用。可用 --no-deepseek 关闭')
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        server = Console(args.root, args.port, deepseek=args.deepseek, explore_only=args.explore_only)
    except (OSError, ValueError, OverflowError):
        parser.error('请检查原工作台目录、device.lock 与端口')
    with server:
        url = 'http://' + server.host + '/'
        print(url, flush=True)
        if not args.no_open:
            threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0
