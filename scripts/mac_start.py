"""Optional single-operator macOS handoff. Manual UI or one explicit, local exploration."""
import ctypes
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time

BASE = '7c1e36ff6d025e397e2c1ff8ff64003d5d498f87'
EXPLORER_VERSION = '0.3.0-preview.24'
CONTINUATION_SOURCE = 'd0395c0f2ae3356c39494101ef857c9ce208d69c'
CONTINUATION_BUNDLE = '15b0789457b9a7b64b5d7552830c563c124b26e12d0a2f889dc802f66c314d16'
PAIRED_CAPTURE = 'paired-v1'
DRIVER_READY = 'ATW_CAPTURE_DRIVER_8_7_3_READY_V1'
CAPTURE_LOG_SHA256 = '823a362b63d2fa90e719b8e74f2d275931b7aa190497b543f3784c373f6140ee'
PRIOR_EXPLORER = '0.3.0-preview.1'
IDLE_EVIDENCE_SHA256 = '179a92e80356dd9b42fad34e3e496221e929ba97481e431fc1f9734be4daa589'
LAUNCH_EVIDENCE_SHA256 = '098de38b7d7d97edd684cd0bf5d149d7139ed9707edb556eb67fcfc9ff3aeb61'
OLD = 'b125fa402e61cf961db21a59a2d1f539195196d2'
BUILD = 'c41fc8e1d5063b82761640fb3a5c51ff8a462c3bfd34b80aff17bfa8ab24fb98'
HOME = Path.home()
STORE = HOME / 'Library/Application Support/ATW-Mac-Start'
PATHS = set('root frozen python bundle adb sdk node appium driver protected appium_home dependencies driver_deps modules log old_log approval report'.split())
PORT = {'old': 8711, 'console': 18711, 'driver': 14723}
SYSTEM = {'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'LC_ALL': 'C'}


class Hold(Exception):
    pass


def check(ok, reason):
    if not ok:
        raise Hold(reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()


def regular(p, private=False):
    s = p.lstat()
    check(stat.S_ISREG(s.st_mode) and p.resolve(strict=True) == p, '文件类型或路径异常')
    if private:
        check(s.st_uid == os.getuid() and not s.st_mode & 0o077 and s.st_nlink == 1, '记录权限异常')
    return s


def read(p, private=False):
    regular(p, private)
    return json.loads(p.read_bytes())


def atomic(p, data):
    if os.path.lexists(p):
        regular(p, True)
    fd, tmp = tempfile.mkstemp(dir=p.parent)
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, p)
        directory = os.open(p.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(tmp).unlink(missing_ok=True)


def inventory(base, allowed=(), *, exact_files=None):
    # The approved distribution must be self-contained, including driver dependencies.
    result = {}
    for parent, dirs, files in os.walk(base, onerror=lambda e: fail_io(e)):
        for name in dirs + files:
            p = Path(parent) / name
            if p.is_symlink():
                check(exact_files is None, '续接包中出现链接')
                check(any(p.resolve(strict=True).is_relative_to(t) for t in (base, *allowed)), '外部依赖链接')
                result[str(p.relative_to(base))] = 'link:' + os.readlink(p)
            elif name in files:
                st = regular(p)
                check(exact_files is None or st.st_nlink == 1, '续接包中出现硬链接')
                result[str(p.relative_to(base))] = digest(p.read_bytes())
    check(result, '空制品')
    check(exact_files is None or len(result) == exact_files, '续接包文件数量不匹配')
    return digest(canonical(result))


def fail_io(error):
    raise error


def terminal(folder, receipt):
    status = receipt.get('status')
    if not receipt.get('ended') or receipt.get('exit_code') != (0 if status == 'completed' else 2):
        return False
    if status in ('completed', 'invalid'):
        # Check cessation independently of the current console's content validator.
        # A prior build's completed receipt may be displayed as invalid today.
        if (receipt.get('client_exit') != 0 or receipt.get('tool_calls') != 0
                or receipt.get('task_sha256') != digest((folder/'task.json').read_bytes())
                or read(folder/'deputy/receipt.json') != receipt):
            return False
        if status == 'completed':
            for name, key in (('request.txt', 'input'), ('result.txt', 'output')):
                path = folder/'deputy'/name
                regular(path)
                data = path.read_bytes()
                if (not data or receipt.get(key+'_bytes') != len(data)
                        or receipt.get(key+'_sha256') != digest(data)):
                    return False
        return True
    return status == 'blocked'


def removal(line, key):
    return bool(key and re.search(r"Removing session (['\"]?)" + re.escape(key) +
                                  r"\1 from (?:our master )?session list\b", line))


def historical_exit(marker):
    record = read(marker)
    if record.get('closed') is True:
        return True
    key = record.get('id')
    if not isinstance(key, str) or not re.fullmatch('[a-f0-9-]{32,40}', key):
        return False
    folder = marker.parent.parent
    events = folder/'events.jsonl'
    log = folder/'appium.log'
    regular(events)
    regular(log)
    data = events.read_bytes()
    if digest(data) != read(folder/'terminal.json').get('events'):
        return False
    exits = [e for e in map(json.loads, data.splitlines()) if e.get('event') == 'private_exit']
    if len(exits) != 1 or exits[0].get('rc') != 0 or exits[0].get('no_listener') is not True:
        return False
    text = log.read_text()
    lines = [line for line in text.splitlines()
             if removal(line, key)]
    if len(lines) != 1:
        return False
    tail = text.split(lines[0], 1)[1].split('--> POST /session ', 1)[0]
    return all(term in tail for term in ('forward --remove', 'successfully closed',
                                          'Got response with status 200'))


def exploration_ended(task, key, *, reviewed_abort=False):
    check(re.fullmatch('ex-[a-f0-9]{16}', key) and task.get('key') == key
          and task.get('profile') == 'explore'
          and task.get('status') in {'completed', 'insufficient', 'stopped', 'failed', 'blocked'}
          and task.get('checking', False) is False and task.get('active', False) is False
          and task.get('restored', True) is True
          and (task.get('cleanup') == 'confirmed' or
               (reviewed_abort is True and task.get('cleanup') == 'unknown' and task['status'] == 'blocked') or
               (task.get('cleanup') == 'not_created' and task['status'] in ('blocked', 'stopped')))
          and not task.get('review_consent') and not task.get('deputy'),
          '通用探索未结束或清理未确认')


def _reviewed_source(stem, expected, name, *args):
    """Only run the reviewed standalone source bytes. Never import from the bundle."""
    scripts = Path(__file__).resolve(strict=True).parent
    source = scripts/(stem+'.py')
    if not os.path.lexists(source) and scripts.name == 'scripts':
        source = scripts.parent/'workbench/clone'/(stem+'.py')
    try:
        regular(source)
        data = source.read_bytes()
        check(digest(data) == expected, '未核准的只读复核程序')
        # The launcher runs with -I. No sys.path change, bytecode lookup or
        # second read of the source after digest verification.
        module = {'__name__': '_'+stem, '__file__': str(source)}
        exec(compile(data, str(source), 'exec', dont_inherit=True), module)
        return module[name](*args)
    except Hold:
        raise
    except Exception:
        raise Hold('只读复核程序或证据不可用') from None


def evidence(name, *args):
    return _reviewed_source('idle_evidence', IDLE_EVIDENCE_SHA256, name, *args)


def launch_evidence(name, *args):
    return _reviewed_source('launch_evidence', LAUNCH_EVIDENCE_SHA256, name, *args)


def aborted_idle(folder, task):
    # Only the independently attested failed creation. Do not close a marker
    # or change the original verdict from the device or HTTP response alone.
    if not (task.get('profile') == 'explore' and task.get('origin') == 'console'
            and re.fullmatch('ex-[a-f0-9]{16}', folder.name)
            and task.get('key') == task.get('id') == folder.name
            and task.get('capture_mode') == PAIRED_CAPTURE
            and task.get('restored') is True and task.get('cleanup') == 'unknown'
            and task.get('status') == 'blocked' and task.get('exit_code') == 2
            and task.get('checking', False) is False and task.get('active', False) is False
            and launch_evidence('confirmed_abort', folder) is True):
        return False
    marker = read(folder/'session.private.json')
    return (isinstance(marker, dict) and set(marker) == {'creating'}
            and isinstance(marker['creating'], str) and marker['creating']
            and read(folder/'task.json') == task)


def no_change(folder):
    return evidence('no_change', folder) is True


def reconciled_idle(folder, task):
    # This permits handoff only. Never rewrite the original verdict or marker.
    return (task.get('version') == '0.3.0-preview.11'
            and task.get('revision') == '88ffb4c966d4dd74434ba780b6c2637451dfd1b0'
            and task.get('restored') is False and task.get('cleanup') == 'unknown'
            and task.get('profile') == 'paired' and task.get('origin') == 'console'
            and task.get('key') == folder.name and re.fullmatch('ui-[a-f0-9]{16}', folder.name)
            and task.get('status') == 'blocked' and task.get('exit_code') == 2
            and task.get('phase') == 'first' and task.get('checking', False) is False
            and task.get('active', False) is False
            and evidence('reconciled', folder) is True and read(folder/'task.json') == task)


def activation_idle(folder, task):
    """A rejected L01 with no change may be idle. Its verdict stays blocked."""
    return (task.get('restored') is False and task.get('cleanup') == 'confirmed'
            and task.get('profile') == 'paired' and task.get('origin') == 'console'
            and task.get('key') == folder.name and re.fullmatch('ui-[a-f0-9]{16}', folder.name)
            and task.get('status') == 'blocked' and task.get('exit_code') == 2
            and task.get('phase') == 'first' and task.get('version') == PRIOR_EXPLORER
            and task.get('checking', False) is False and task.get('active', False) is False
            and no_change(folder) is True and read(folder/'task.json') == task)


def idle_queue(root, *, with_abort=False):
    incident = None
    aborted = None
    seen = False
    for parent in (root, root/'exploration', root/'clone-v1'):
        check(not parent.is_symlink(), '队列路径异常')
        if parent == root/'clone-v1' and not parent.exists():
            continue
        for folder in parent.iterdir():
            check(not folder.is_symlink(), '队列子项链接')
            if not folder.is_dir():
                continue
            path = folder/'task.json'
            if not os.path.lexists(path):
                check(parent != root/'clone-v1' or not re.fullmatch('[A-Za-z0-9_-]{1,64}', folder.name),
                      '任务落盘未完成')
                continue
            task = read(path)
            seen |= parent == root/'exploration'
            if parent == root/'clone-v1' and (task.get('profile') == 'explore'
                                              or re.fullmatch('ex-[a-f0-9]{16}', folder.name)):
                if aborted_idle(folder, task):
                    check(aborted is None, '多份建会失败复核记录')
                    aborted = folder
                exploration_ended(task, folder.name, reviewed_abort=folder == aborted)
                check(not any(os.path.lexists(folder/name) for name in ('deputy-consent.json', 'deputy.json')),
                      '通用探索出现非预期委派')
            if parent == root/'clone-v1' and reconciled_idle(folder, task):
                check(incident is None, '多份事故记录')
                incident = folder
                regular(folder/'first/session.private.json')
            else:
                check(task.get('status') in {'completed', 'finished', 'verified', 'failed', 'blocked',
                                             'stopped', 'insufficient', 'passed'}
                      and (task.get('cleanup') in (None, 'confirmed', 'not_created') or folder == aborted)
                      and (task.get('restored', True) is True or
                           (parent == root/'clone-v1' and activation_idle(folder, task))),
                      '任务活动或清理未确认')
            deputy = folder/'deputy.json'
            if os.path.lexists(folder/'deputy-consent.json') or os.path.lexists(deputy):
                receipt = read(deputy)
                check(terminal(folder, receipt),
                      '委派未确认终态')
    check(seen, '缺原队列')
    checked_abort = False
    for parent, dirs, files in os.walk(root, onerror=fail_io):
        check(not any((Path(parent)/d).is_symlink() for d in dirs), '队列目录链接')
        if 'session.private.json' in files:
            marker = Path(parent)/'session.private.json'
            if incident and marker == incident/'first/session.private.json':
                check(reconciled_idle(incident, read(incident/'task.json')), '事故复核已变化')
            elif aborted and marker == aborted/'session.private.json':
                check(aborted_idle(aborted, read(aborted/'task.json')), '建会失败复核已变化')
                checked_abort = True
            else:
                check(historical_exit(marker), '会话未确认关闭')
    check(aborted is None or checked_abort, '建会失败原始标记缺失')
    return (incident, aborted) if with_abort else incident


def trace_idle(text):
    """Accept only a complete, unambiguous Appium lifecycle, never /status alone."""
    text = re.sub(r'\x1b\[[0-9;]*m', '', text)
    check(text.count('Welcome to Appium') == 1 and text.endswith('\n')
          and 'Appium REST http interface listener started' in text, '日志起点或末尾不完整')
    active = None
    phase = 'idle'
    policy_error = False
    for line in text.splitlines():
        check(not re.search(r'(?:-->|<--) POST /session(?:/)?(?:\?|$|/ )', line),
              '非标准建会日志')
        if '--> POST /session ' in line:
            check(phase == 'idle', '并发会话')
            phase = 'starting'
            policy_error = False
        elif phase == 'starting' and 'Encountered internal error running command: Error: policy_profile: unsupported capability' in line:
            policy_error = True
        elif '<-- POST /session 500 ' in line:
            check(phase == 'starting' and policy_error and active is None, '建会失败归属未知')
            phase = 'idle'
        elif 'session created successfully, session' in line:
            match = re.search(r'session created successfully, session ([a-f0-9-]+)(?: added to master session list)?\s*$', line)
            check(phase == 'starting' and match, '会话归属不明')
            active, phase = match[1], 'created'
        elif '<-- POST /session ' in line:
            check(phase == 'created' and '<-- POST /session 200 ' in line, '建会未知')
            phase = 'live'
        elif re.search(r'--> DELETE /session/[^/ ]+ ', line):
            check(phase == 'live' and f'--> DELETE /session/{active} ' in line, '删除归属不明')
            phase = 'closing'
        elif 'Removing session ' in line:
            check(phase == 'closing' and removal(line, active), '移除不明')
            phase = 'removed'
        elif re.search(r'<-- DELETE /session/[^/ ]+ ', line):
            check(phase == 'removed' and f'<-- DELETE /session/{active} 200 ' in line, '退出未确认')
            active, phase = None, 'idle'
    check(phase == 'idle', '会话仍活动')


def run(*argv, empty=False):
    proc = subprocess.run(argv, capture_output=True, text=True, env=SYSTEM, timeout=5)
    check(not proc.stderr and (proc.returncode == 0 or
          (empty and proc.returncode == 1 and not proc.stdout)), '进程观测不完整')
    return proc.stdout.strip()


def lsof(*args):
    rows = run('/usr/sbin/lsof', '-nP', *args, empty=True).splitlines()
    # lsof versions differ on implicit descriptor records in field output.
    return [line for line in rows if not (line.startswith('f') and any(
        arg.startswith('-F') and 'f' not in arg for arg in args))]


def listener(port):
    rows = lsof('-iTCP:' + str(port), '-sTCP:LISTEN', '-Fpn')
    if not rows:
        return None
    check(len(rows) == 2 and rows[1] == f'n127.0.0.1:{port}', '监听冲突')
    return int(rows[0][1:])


def token(pid):
    check(type(pid) is int and pid > 1, 'PID 异常')
    proc = ctypes.CDLL('/usr/lib/libproc.dylib')
    path = ctypes.create_string_buffer(4096)
    info = ctypes.create_string_buffer(136)  # Darwin proc_bsdinfo, last two uint64 = start timeval
    check(proc.proc_pidpath(pid, path, len(path)) > 0 and
          proc.proc_pidinfo(pid, 3, 0, info, len(info)) == len(info), '进程身份缺失')
    check(run('/bin/ps', '-p', str(pid), '-o', 'uid=') == str(os.getuid()), '其他用户进程')
    return [pid, info.raw[-16:].hex(), os.fsdecode(path.value)]


def cwd_matches(pid, cwd):
    # Name reconstruction is not authoritative on Darwin; use the kernel vnode.
    info = cwd.stat()
    fields = lsof('-a', '-p', str(pid), '-d', 'cwd', '-FpDi')
    return (len(fields) == 3 and fields[0] == f'p{pid}' and fields[1].startswith('D')
            and int(fields[1][1:], 16) == info.st_dev and fields[2] == f'i{info.st_ino}'
            and cwd.stat().st_ino == info.st_ino and cwd.stat().st_dev == info.st_dev)


def identity(pid, argv, cwd):
    start = token(pid)
    check(Path(start[2]).samefile(argv[0]) and
          cwd_matches(pid, cwd) and
          run('/bin/ps', '-ww', '-p', str(pid), '-o', 'command=') == ' '.join(argv)
          and token(pid) == start, '启动参数、工作目录或身份不同')
    return start


def get(port, path='/api/tasks'):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
    try:
        conn.request('GET', path)
        res = conn.getresponse()
        check(res.status == 200, '服务状态未知')
        return json.loads(res.read(4 << 20))
    finally:
        conn.close()


def exploration_only(state):
    flag = state.get('explore_only', False)
    check(type(flag) is bool, '交接模式不明')
    check('capture_mode' not in state or (flag and state['capture_mode'] == PAIRED_CAPTURE),
          '专用采集模式不明')
    return flag


def capture_filter(p):
    path = p['bundle']/'scripts/capture_log.js'
    regular(path)
    check(digest(path.read_bytes()) == CAPTURE_LOG_SHA256, '专用日志过滤程序不匹配')
    regular(p['driver'])
    check(DRIVER_READY.encode() in p['driver'].read_bytes(), '缺少经核准的设备端采集驱动入口')
    return path


def capture_option(host):
    value = os.environ.get('ATW_CAPTURE_MODE')
    check(value in (None, PAIRED_CAPTURE), '专用采集模式不明')
    if value is not None:
        capture_filter(host.p)
    return value


def check_exploration_bundle(host):
    bundle = host.p['bundle']
    version = read(bundle/'workbench/clone/contract.json')['operator']['version']
    if version == EXPLORER_VERSION:
        return
    # The unlaunched task was sealed against one immutable preview.18 build.
    # Recheck both the independent pins and the actual directory before option 5.
    check(version == '0.3.0-preview.18' and os.environ.get('ATW_CAPTURE_MODE') == PAIRED_CAPTURE
          and host.pins.get('source_commit') == CONTINUATION_SOURCE
          and host.pins.get('bundle') == CONTINUATION_BUNDLE
          and (bundle/'SOURCE_COMMIT').read_bytes() == (CONTINUATION_SOURCE+'\n').encode()
          and inventory(bundle, exact_files=144) == CONTINUATION_BUNDLE,
          '请先核对支持仅探索模式的发行版本')


def drained(data, root=None, *, explore_only=False, capture_mode=None):
    check(data['active'] is None, '控制台忙')
    check(exploration_only(data) is explore_only and data.get('capture_mode') == capture_mode
          and data['deepseek'] is (not explore_only), '控制台模式与交接记录不一致')
    for task in data['tasks']:
        if task.get('profile') == 'explore':
            check(task.get('active') is False, '通用探索活动状态未知')
            abort = task.get('cleanup') == 'unknown'
            if abort:
                check(root and re.fullmatch('ex-[a-f0-9]{16}', task['key']), '缺少建会失败原件')
                folder = root/'clone-v1'/task['key']
                saved = read(folder/'task.json')
                fields = ('profile', 'origin', 'status', 'phase', 'exit_code', 'cleanup',
                          'restored', 'build', 'package')
                check(aborted_idle(folder, saved) and task.get('confirmed_abort', True) is True
                      and all(k in saved and task.get(k) == saved[k] for k in fields)
                      and all(k not in task or task[k] == saved[k] for k in ('revision', 'capture_mode')),
                      '建会失败记录不一致或未确认退出')
            exploration_ended(task, task['key'], reviewed_abort=abort)
            if root:
                if not abort:
                    saved = read(root/'clone-v1'/task['key']/'task.json')
                exploration_ended(saved, task['key'], reviewed_abort=abort)
                check(all(saved[k] == task[k] for k in ('status', 'cleanup')),
                      '通用探索终态不一致')
            continue
        if task.get('restored') is False or task.get('cleanup') == 'unknown':
            check(root and re.fullmatch('ui-[a-f0-9]{16}', task['key']) and task['active'] is False,
                  '未确认历史交接记录')
            folder = root/'clone-v1'/task['key']
            saved = read(folder/'task.json')
            fields = ('profile', 'origin', 'phase', 'status', 'exit_code', 'cleanup',
                      'restored', 'revision', 'build')
            check(all(task[k] == saved[k] for k in fields)
                  and (activation_idle(folder, saved) or reconciled_idle(folder, saved)),
                  '未确认历史唤醒结果')
        ended_on_disk = False
        if root and task['deputy'].get('status') == 'invalid':
            check(re.fullmatch('ui-[a-f0-9]{16}', task['key']), '任务编号异常')
            folder = root/'clone-v1'/task['key']
            receipt = read(folder/'deputy.json')
            ended_on_disk = (receipt.get('status') in ('invalid', 'completed')
                             and terminal(folder, receipt))
        check(task['status'] in {'verified', 'failed', 'blocked'} and not task['active']
              and (not task['review_consent'] or ended_on_disk or task['deputy'].get('status') in ('completed', 'blocked')),
              '任务或委派未终结')


def wait_for(predicate):
    until = time.monotonic() + 30
    while not predicate():
        check(time.monotonic() < until, '等待超时，保留交接记录')
        time.sleep(.25)


def quiet(pid, port):
    check(not lsof('-a', '-p', str(pid), '-iTCP:'+str(port), '-sTCP:ESTABLISHED')
          and not run('/usr/bin/pgrep', '-P', str(pid), empty=True), '存在连接或子进程')


def approved_bytes(p):
    pins = {k: digest(p[k].read_bytes()) for k in ('python', 'node', 'adb', 'appium')}
    pins['sdk_adb'] = digest((p['sdk']/'platform-tools/adb').read_bytes())
    pins['bundle'] = inventory(p['bundle'])
    bases = ('protected', 'dependencies', 'driver_deps', 'appium_home', 'modules')
    allowed = tuple(p[k] for k in bases)
    for k in bases:
        pins[k] = inventory(p[k], allowed)
    return pins


def verify_distribution(p, approval):
    """Compare an independently approved source and all distribution bytes."""
    source = p['bundle']/'SOURCE_COMMIT'
    regular(source)
    commit = source.read_text('ascii').strip()
    if 'source_commit' in approval:
        check(commit not in (OLD, BASE) and re.fullmatch('[a-f0-9]{40}', commit)
              and approval['source_commit'] == commit, '新版提交与核准记录不符')
        contract = read(p['bundle']/'workbench/clone/contract.json')
        check(contract['operator']['version'] in (PRIOR_EXPLORER, '0.3.0-preview.2', '0.3.0-preview.3', '0.3.0-preview.4', '0.3.0-preview.5', '0.3.0-preview.6', '0.3.0-preview.7', '0.3.0-preview.8', '0.3.0-preview.9', '0.3.0-preview.10', '0.3.0-preview.11', '0.3.0-preview.12', '0.3.0-preview.15', '0.3.0-preview.16', '0.3.0-preview.17', '0.3.0-preview.18', '0.3.0-preview.19', '0.3.0-preview.20', '0.3.0-preview.21', '0.3.0-preview.22', '0.3.0-preview.23', EXPLORER_VERSION), '新版发行版本不符')
    else:
        check(commit == BASE, '缺少新版独立核准记录')
    pins = approved_bytes(p)
    if commit != BASE:
        pins['source_commit'] = commit
    check(pins == approval, '独立核准摘要不匹配')


def exclusive_owner(lock, pid, rows):
    expected = [f'p{pid}', 'lW']
    if rows == expected:
        return
    # Darwin lsof may omit the lock mode. Sole open FD alone is not proof.
    check(rows == [f'p{pid}', 'l'], '锁持有者不符')
    try:
        fd = os.open(lock, os.O_RDONLY | os.O_NOFOLLOW | os.O_SHLOCK | os.O_NONBLOCK)
    except BlockingIOError:
        check(lsof('-Fpl', str(lock)) == rows, '锁持有者发生变化')
        return
    os.close(fd)
    raise Hold('未证实原排他锁')


class Mac:
    def __init__(self, paths):
        check(sys.platform == 'darwin' and set(paths) == PATHS, 'Mac 路径配置不完整')
        self.p = p = {k: Path(v) for k, v in paths.items()}
        check(all(v.is_absolute() and v.resolve(strict=True) == v for k, v in p.items() if k != 'report'), '路径未规范化')
        self.lock = p['root']/'device.lock'
        self.oldpid = p['frozen']/'service.pid'
        self.proc = {}
        self.pins = read(p['approval'], True)
        self.verify()
        self.scope = digest(canonical([paths, self.pins, self.inode()]))
        self.env = dict(SYSTEM, HOME=str(HOME), PYTHONNOUSERSITE='1', ANDROID_HOME=str(p['sdk']),
                        ANDROID_SDK_ROOT=str(p['sdk']), AT01_ADB=str(p['adb']))
        for k in ('LANG', 'TMPDIR', 'USER', 'LOGNAME'):
            if k in os.environ:
                self.env[k] = os.environ[k]
        self.env['PATH'] = ':'.join(str(p[k].parent) for k in ('python', 'node', 'adb')) + ':' + SYSTEM['PATH']

    def inode(self):
        s = regular(self.lock)
        check(s.st_uid == os.getuid() and s.st_nlink == 1, '原锁异常')
        return [s.st_dev, s.st_ino]

    def verify(self):
        p = self.p
        check(read(p['approval'], True) == self.pins, '核准记录已变更')
        check(p['driver'].is_relative_to(p['protected']) and p['driver'].name == 'index.js'
              and (p['appium_home']/'node_modules/appium-uiautomator2-driver/build/lib/index.js')
              .samefile(p['driver'])
              and any(p['appium'].is_relative_to(p[k]) for k in ('dependencies', 'modules'))
              and p['appium'].is_file() and p['driver'].is_file()
              and (p['sdk']/'platform-tools/adb').is_file(), '发行物不匹配')
        verify_distribution(p, self.pins)
        folder = p['frozen']/'workbench'
        files = [*(folder/'blind').glob('*.py'), folder/'blind/index.html',
                 folder/'blind/policy.json', folder/'__init__.py', folder/'explore.py']
        for f in files:
            regular(f)
        self.runtime = {str(f.relative_to(p['frozen'])): digest(f.read_bytes()) for f in files}
        check(digest(canonical(self.runtime)) == BUILD, '冻结程序不一致')
        regular(p['old_log'], True)

    def command(self, role, state):
        p = self.p
        if role == 'old':
            return [str(p['python']), '-B', '-m', 'workbench.blind.service', '--root', str(p['root']),
                    '--port', '8711', '--device', state['alias'], '--commit', OLD], p['frozen']
        if role == 'driver':
            exploration_only(state)
            options = ['--require', str(capture_filter(p))] if 'capture_mode' in state else []
            return [str(p['node']), *options, './'+p['appium'].name, '--address', '127.0.0.1', '--port',
                    str(PORT[role]), '--use-drivers', 'uiautomator2', '--log-no-colors'], p['appium'].parent
        mode = ['--no-deepseek', '--explore-only'] if exploration_only(state) else ['--deepseek']
        return [str(p['python']), '-B', '-m', 'workbench', 'console', *mode,
                '--root', str(p['root']), '--port', str(PORT[role]), '--no-open'], p['bundle']

    def ticket(self, role, state, pid):
        return identity(pid, *self.command(role, state))

    def lock_owner(self, state, pid=None):
        check(state['inode'] == self.inode(), '锁已更换')
        rows = lsof('-Fpl', str(self.lock))
        if pid is None:
            check(not rows, '原锁未释放')
        else:
            exclusive_owner(self.lock, pid, rows)
        check(self.inode() == state['inode'], '锁已更换')

    def driver_trace(self, path, raw):
        check(path.parent == STORE and re.fullmatch('[0-9a-f]{32}[.]log', path.name)
              and path != self.p['log'], '专属日志路径异常')
        incident, aborted = idle_queue(self.p['root'], with_abort=True)
        # The verifier binds the original log identity and exact bytes. A damaged
        # original must raise. Only a different generation may return None.
        offset = evidence('reviewed_prefix', incident, path, raw) if incident else None
        text = re.sub(r'\x1b\[[0-9;]*m', '', raw.decode())
        check('ATW_CAPTURE_AUDIT_INVALID' not in text.splitlines(), '专用日志含未识别的会话记录')
        if offset is None:
            rejected = b'--> POST /session -\n<-- POST /session 500 -\n'
            reviewed = None
            lines = raw.splitlines(keepends=True)
            imports = b''
            if (len(lines) >= 3 and lines[-2].startswith(b'[Appium] Requiring driver at ')
                    and lines[-2] in lines[:4]):
                imports = lines[-2]
                rejected = b'--> POST /session -\n'+imports+b'<-- POST /session 500 -\n'
            if aborted and b'\n'+rejected in raw and text.splitlines().count(DRIVER_READY) == 1:
                reviewed = launch_evidence('reviewed_abort', self.p['root'], path, raw)
            if reviewed is not None:
                # Only the exact reviewed two lines may be absent. Check every
                # other byte, including the complete prior probe and any tail.
                check(type(reviewed) is bytes and raw.count(rejected) == 1
                      and reviewed == raw.replace(rejected, imports, 1), '建会失败日志边界异常')
            trace_idle(text if reviewed is None else reviewed.decode())
        else:
            check(type(offset) is int and 0 < offset <= len(raw) and raw[offset-1:offset] == b'\n'
                  and raw.endswith(b'\n') and text.count('Welcome to Appium') == 1
                  and 'Appium REST http interface listener started' in text,
                  '事故日志边界异常')
            check(evidence('_check_tail', raw[offset:]) is True, '已核验的专属日志出现新请求')
        return text

    def log_idle(self, pid, path, *, dedicated=False):
        s = regular(path, True)
        check(lsof('-a', '-p', str(pid), '-d', '1', '-Fn') == [f'p{pid}', 'n'+str(path)],
              '日志非本进程')
        raw = path.read_bytes()
        text = self.driver_trace(path, raw) if dedicated else raw.decode()
        if not dedicated:
            trace_idle(text)
        after = regular(path, True)
        # Reading may change atime, never use it as an identity component.
        fields = ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns', 'st_ctime_ns')
        check(abs(s.st_birthtime - int.from_bytes(bytes.fromhex(token(pid)[1])[:8], 'little')) < 5
              and s.st_size == len(raw) and all(getattr(after,k) == getattr(s,k) for k in fields), '日志代次不符')
        return text

    def shared(self, state):
        public, adb = listener(4723), listener(5037)
        check(public and adb, '原服务缺失')
        current = [token(public), token(adb)]
        check(current[0][2] == str(self.p['node']) and current[1][2] == str(self.p['adb'])
              and current == state.setdefault('shared', current), '共享进程身份变化')
        check(not listener(8200), '发现转发占用')
        quiet(public, 4723)
        self.log_idle(public, self.p['log'])
        idle_queue(self.p['root'])

    def old(self, state):
        pid = listener(8711)
        data = get(8711)
        original = [task for f in (self.p['root']/'exploration').glob('*/task.json')
                    if (task := read(f)).get('commit') == OLD and task.get('manifest') == data['manifest']]
        check(original and all(t.get('device') == data['device'] for t in original),
              '原服务与登记不符')
        snapshot = digest(canonical(data))
        check(state.setdefault('original', snapshot) == snapshot, '原服务登记或任务变化')
        alias = data['device']
        check(re.fullmatch('[A-Za-z][A-Za-z0-9_-]{0,47}', alias)
              and alias == state.setdefault('alias', alias)
              and data['active'] is None and data['commit'] == OLD
              and data['manifest']['runtime'] == self.runtime and data['manifest']['build'] == BUILD,
              '旧服务版本、配置或活动状态不同')
        for fd in ('1', '2'):
            check(lsof('-a', '-p', str(pid), '-d', fd, '-Fn') ==
                  [f'p{pid}', 'n'+str(self.p['old_log'])], '原日志归属不符')
        self.lock_owner(state, pid)
        quiet(pid, 8711)
        return self.ticket('old', state, pid)

    def prepare(self, *, capture_mode=None):
        # An isolated capture driver cannot serve ordinary tasks. Detect a
        # stale paths.json before stopping anything, never during restoration.
        if capture_mode is None:
            check(DRIVER_READY.encode() not in self.p['driver'].read_bytes(),
                  '当前为设备端采集驱动，请核对仅探索配置或恢复原驱动路径')
        state = dict(scope=self.scope, inode=self.inode())
        self.shared(state)
        check(os.access(self.p['old_log'], os.W_OK) and os.access(self.oldpid.parent, os.W_OK)
              and all(os.access(self.p[k], os.X_OK) for k in ('python', 'node', 'adb')),
              '缺少恢复条件')
        state['old'] = self.old(state)
        regular(self.oldpid, True)
        check(int(self.oldpid.read_text()) == state['old'][0], '旧 PID 记录不符')
        check(not listener(PORT['driver']) and not listener(PORT['console']), '独立端口被占用')
        return state

    def driver(self, state):
        exploration_only(state)
        pid = state['driver'][0]
        check(listener(PORT['driver']) == pid and self.ticket('driver', state, pid) == state['driver'],
              '独立服务身份发生变化')
        text = self.log_idle(pid, STORE/state['log'], dedicated=True)
        if 'capture_mode' in state:
            check(text.splitlines().count(DRIVER_READY) == 1, '设备端采集驱动未确认')
        paths = re.findall(r'^\[Appium\] Requiring driver at (.+)$', text, re.M)
        check(len(set(paths)) == 1 and (self.p['protected']/paths[0]).resolve(strict=True) == self.p['driver']
              and get(PORT['driver'], '/status')['value']['ready'] is True, '受保护驱动未确认')
        quiet(pid, PORT['driver'])

    def guard(self, role, state):
        self.shared(state)
        if role == 'old':
            self.verify()
            check(not listener(PORT['console']) and not listener(PORT['driver']), '独立端口被占用')
            check(self.old(state) == state['old'] and
                  int(self.oldpid.read_text()) == state['old'][0], '原进程发生变化')
            return
        self.lock_owner(state)
        check(not listener(8711), '原服务意外重开')
        if role == 'console':
            check(listener(PORT[role]) == state[role][0], '控制台已变更')
            drained(get(PORT[role]), self.p['root'], explore_only=exploration_only(state),
                    capture_mode=state.get('capture_mode'))
            quiet(state[role][0], PORT[role])
        else:
            check(not listener(PORT['console']), '控制台未退出')
        self.driver(state)

    def stop(self, role, state):
        try:
            self.guard(role, state)
            pid = state[role][0]
            if role == 'console':
                drained(get(PORT[role]), self.p['root'], explore_only=exploration_only(state),
                        capture_mode=state.get('capture_mode'))
                self.lock_owner(state)
            elif role == 'old':
                check(get(8711)['active'] is None, '旧队列重新活动')
                self.lock_owner(state, pid)
            check(self.ticket(role, state, pid) == state[role], 'PID 已复用')
        except (Exception, KeyboardInterrupt) as exc:
            raise NotSignalled('发信号前复核未通过，未发停止请求') from exc
        # Never classify an error during or after the signal as safe to retry.
        os.kill(pid, signal.SIGINT if role == 'console' else signal.SIGTERM)

    def gone(self, role, state):
        pid = state[role][0]
        if role in self.proc:
            self.proc[role].poll()
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            check(not listener(PORT[role]), '端口未归还')
            self.lock_owner(state)
            return True
        check(token(pid) == state[role], 'PID 已复用')
        return False

    def spawn(self, role, state):
        argv, cwd = self.command(role, state)
        env = self.env.copy()
        if role == 'console':
            env['AT01_APPIUM_PORT'] = str(PORT['driver'])
            if 'capture_mode' in state:
                env['ATW_CAPTURE_MODE'] = state['capture_mode']
        elif role == 'driver':
            env['APPIUM_HOME'] = str(self.p['appium_home'])
        from contextlib import nullcontext
        try:
            output = nullcontext(subprocess.DEVNULL)
            if role == 'driver':
                output = (STORE/state['log']).open('xb')
            elif role == 'old':
                output = self.p['old_log'].open('ab')
            with output as log:
                child = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                         stdout=log, stderr=log, start_new_session=True, close_fds=True)
        except OSError:
            if role == 'old':
                raise
            raise NoChild('启动失败，未创建子进程') from None
        self.proc[role] = child
        return token(child.pid)

    def ready(self, role, state):
        pid = state[role][0]
        def listening():
            check(role not in self.proc or self.proc[role].poll() is None, '启动进程已退出')
            return listener(PORT[role])
        wait_for(listening)
        check(listener(PORT[role]) == pid and self.ticket(role, state, pid) == state[role],
              '新服务身份不符')
        if role == 'old':
            self.verify()
            self.shared(state)
            check(self.old(state) == state['old'], '恢复核对失败')
            regular(self.oldpid, True)
            check(int(self.oldpid.read_text()) in (pid, state['previous']), 'PID 记录已被替换')
            if int(self.oldpid.read_text()) != pid:
                check(state['phase'] == 'check:old', '恢复后的 PID 记录不一致')
                atomic(self.oldpid, f'{pid}\n'.encode())
            check(int(self.oldpid.read_text()) == pid and self.old(state) == state['old'], '恢复回读失败')
        else:
            self.guard(role, state)

    def vacant(self, role, state):
        self.verify()
        self.shared(state)
        self.lock_owner(state)
        check(not listener(8711) and not listener(PORT['console']), '服务端口冲突')
        regular(self.oldpid, True)
        check(int(self.oldpid.read_text()) == state['previous'], '原 PID 记录改变')
        if role == 'console':
            self.driver(state)
        else:
            check(not listener(PORT['driver']), '独立端口冲突')

    def check_exit(self, state):
        path = STORE/state['log']
        before = regular(path, True)
        self.driver_trace(path, path.read_bytes())
        after = regular(path, True)
        check(all(getattr(before, k) == getattr(after, k) for k in
                  ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns', 'st_ctime_ns')), '退出日志变化')

    def drain(self, state):
        pid = state['console'][0]
        def done():
            check(listener(PORT['console']) == pid and self.ticket('console', state, pid)
                  == state['console'], '控制台身份异常')
            return get(PORT['console'])['active'] is None
        wait_for(done)
        self.guard('console', state)


class NotSignalled(Hold):
    pass


class NoChild(Hold):
    pass


class Handoff:
    """A durable intent without a corresponding receipt is never dispatched again."""
    def __init__(self, host, path):
        self.host, self.path = host, path
        self.s = read(path, True) if os.path.lexists(path) else {'phase': 'new'}

    def mark(self, phase):
        atomic(self.path, canonical(dict(self.s, phase=phase)))
        self.s['phase'] = phase

    def stop(self, role):
        self.host.guard(role, self.s)
        self.mark('stop:'+role)
        try:
            self.host.stop(role, self.s)
        except NotSignalled:
            self.mark('restored' if role == 'old' else role)
            raise
        self.finish_stop(role)

    def finish_stop(self, role):
        wait_for(lambda: self.host.gone(role, self.s))
        if role == 'driver':
            self.host.check_exit(self.s)
        self.mark({'old': 'vacant', 'console': 'driver', 'driver': 'vacant'}[role])

    def launch(self, role):
        self.host.vacant(role, self.s)
        self.mark('start:'+role)
        try:
            ticket = self.host.spawn(role, self.s)
        except NoChild:
            self.mark('driver' if role == 'console' else 'vacant')
            raise
        except OSError:
            # No PID receipt: a failure after exec is not evidence of non-launch.
            raise Hold('缺启动回执，保留现场') from None
        self.s[role] = ticket
        self.mark('check:'+role)
        self.confirm(role)

    def confirm(self, role):
        self.host.ready(role, self.s)
        self.mark('restored' if role == 'old' else role)

    def recover(self):
        s = self.s
        check(s.get('scope') == self.host.scope and re.fullmatch('[0-9a-f]{32}[.]log', s['log'])
              and re.fullmatch('[a-zA-Z][a-zA-Z0-9_-]{0,47}', s['alias']), '本轮配置不符')
        phase = s['phase']
        if phase == 'restored':
            self.host.ready('old', s)
            return
        if phase.startswith('stop:'):
            self.finish_stop(phase.split(':')[1])
        if phase.startswith('check:'):
            role = phase.split(':')[1]
            if role != 'old' and self.host.gone(role, s):
                if role == 'driver':
                    self.host.check_exit(s)
                self.mark('driver' if role == 'console' else 'vacant')
            else:
                self.confirm(role)
        if s['phase'] == 'console':
            if self.host.gone('console', s):
                self.mark('driver')
            else:
                self.host.drain(s)
                self.stop('console')
        if s['phase'] == 'driver':
            if self.host.gone('driver', s):
                self.host.check_exit(s)
                self.mark('vacant')
            else:
                self.stop('driver')
        if s['phase'] == 'vacant':
            self.launch('old')
        check(s['phase'] == 'restored', '未决交接，先人工对账，勿重复启动')

    def preflight(self, *, capture_mode=None):
        check(self.s['phase'] in ('new', 'restored'), '已有交接，请选择恢复')
        current = self.host.prepare(capture_mode=capture_mode)
        if self.s['phase'] == 'restored':
            # A new bundle changes scope. Only the same, freshly checked original
            # service may be handed off after a previous completed handoff.
            check(read(self.path, True) == self.s and all(
                self.s.get(k) == current[k] for k in ('inode', 'alias', 'original')),
                '上次记录、原锁或冻结登记已变化')
        else:
            check(not os.path.lexists(self.path), '已有交接记录')
        return current

    def start(self, interact, *, explore_only=False):
        check(type(explore_only) is bool, '交接模式不明')
        capture_mode = capture_option(self.host) if explore_only else None
        current = self.preflight(capture_mode=capture_mode)
        if self.s['phase'] == 'restored':
            previous = self.path.read_bytes()
            backup = self.path.with_name('handoff-restored-' + digest(previous) + '.json')
            if os.path.lexists(backup):
                regular(backup, True)
                check(backup.read_bytes() == previous, '上次交接存档不符')
            else:
                atomic(backup, previous)
        self.s = current
        if explore_only:
            self.s['explore_only'] = True
            if capture_mode is not None:
                self.s['capture_mode'] = capture_mode
        self.s.update(previous=self.s['old'][0], log=os.urandom(16).hex()+'.log')
        self.stop('old')
        try:
            self.launch('driver')
            self.launch('console')
            interact()
        finally:
            self.recover()


def request_once(package):
    """Use the normal local console endpoint exactly once, without opening a browser."""
    port = PORT['console']
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=15)
    try:
        conn.request('GET', '/')
        res = conn.getresponse()
        page = res.read(1 << 20)
        tokens = re.findall(rb'<meta name="token" content="([a-f0-9]{64})">', page)
        check(res.status == 200 and len(tokens) == 1 and b'data-explore-only="true"' in page,
              '专用控制台未核实')
        conn.request('POST', '/api/explore', canonical({'package': package}), {
            'Content-Type': 'application/json', 'Origin': f'http://127.0.0.1:{port}',
            'X-Console-Token': tokens[0].decode('ascii')})
        res = conn.getresponse()
        check(res.status == 202, '未确认新任务，禁止重新提交')
        receipt = json.loads(res.read(4096))
        check(type(receipt) is dict and set(receipt) == {'key'}
              and re.fullmatch('ex-[0-9a-f]{16}', receipt['key']), '未收到唯一回执')
        return receipt['key']
    finally:
        conn.close()


def once_args():
    package = os.environ.pop('ATW_EXPLORE_PACKAGE', '')
    intent = os.environ.pop('ATW_EXPLORE_INTENT', '')
    check(0 < len(package) <= 255 and re.fullmatch(
        r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+', package), '缺少有效的本轮目标')
    check(re.fullmatch('[A-Za-z0-9_-]{12,96}', intent), '缺少单次任务号')
    return package, STORE / ('once-' + digest(intent.encode('ascii')) + '.json')


def submit_once(flow, package, marker):
    """Caller holds launcher.lock. Persist intent before the only write request."""
    host, state = flow.host, flow.s
    check(exploration_only(state) and state.get('capture_mode') == PAIRED_CAPTURE, '非专用采集模式')
    host.guard('console', state)
    data = get(PORT['console'])
    check(data.get('blocker') is None and data['active'] is None and
          not any(t.get('this_handoff') for t in data['tasks']), '控制台已占用')
    prior = {t['key'] for t in data['tasks']}
    check(len(prior) == len(data['tasks']), '队列重复')
    # Never discard the claim, including on a timeout, interruption or lost reply.
    with os.fdopen(os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'wb') as out:
        out.write(canonical({'phase': 'reserved'}))
        out.flush()
        os.fsync(out.fileno())
    fd = os.open(marker.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    key = request_once(package)
    check(key not in prior, '旧任务回执')
    atomic(marker, canonical({'phase': 'accepted', 'key': key}))
    print('通用探索已受理一次，等待原任务结束。', flush=True)
    while True:
        data = get(PORT['console'])
        rows = data['tasks']
        current = [t for t in rows if t.get('this_handoff') is True]
        check(len(rows) == len(prior) + 1 and {t['key'] for t in rows} == prior | {key}
              and len(current) == 1 and current[0]['key'] == key and current[0]['profile'] == 'explore'
              and current[0]['package'] == package and data['active'] in (key, None)
              and data.get('capture_mode') == PAIRED_CAPTURE and data.get('explore_only') is True,
              '任务身份或队列发生变化，禁止重复提交')
        if data['active'] is None:
            exploration_ended(current[0], key)
            atomic(marker, canonical({'phase': 'finished', 'key': key, 'status': current[0]['status']}))
            return
        time.sleep(2)


def run_once(flow):
    package, marker = once_args()
    check(not os.path.lexists(marker), '本轮已有登记，请查看原任务，不再提交')
    check(capture_option(flow.host) == PAIRED_CAPTURE and
          read(flow.host.p['bundle']/'workbench/clone/contract.json')['operator']['version'] == EXPLORER_VERSION,
          '需要同版设备端采集专用配置')
    flow.start(lambda: submit_once(flow, package, marker), explore_only=True)


def interact(explore_only=False):
    if explore_only:
        print('本轮仅通用探索。已自动带入本机最近的有效目标，可编辑。点「开始探索」，任务结束后关闭网页。')
    else:
        print('通用探索填好包名后点「开始探索」，配对测试直接点「开始配对测试」。等任务及复核完成后关闭网页。')
    url = f'http://127.0.0.1:{PORT["console"]}/' + ('#explore' if explore_only else '')
    subprocess.run(['/usr/bin/open', url], check=True)
    input('确认没有其他使用者、网页已关闭后按回车归还服务：')


def main(args=()):
    os.umask(0o077)
    check(tuple(args) in ((), ('--explore-once',), ('--service-only',)), '启动参数不明')
    choice = '5' if args else input('1 仅看本地报告  2 全部模式  3 核对并恢复  4 仅预检  5 仅通用探索（2 和 5 临停旧服务）  其他退出：')
    if choice not in ('1', '2', '3', '4', '5'):
        return
    s = STORE.lstat()
    check(STORE.resolve() == STORE and stat.S_ISDIR(s.st_mode) and s.st_uid == os.getuid()
          and stat.S_IMODE(s.st_mode) == 0o700, '请核对本机私有目录')
    paths = read(STORE/'paths.json', True)
    if choice == '1':
        report = Path(paths['report'])
        regular(report)
        check(report.name == 'report.html', '仅支持已核准本地报告')
        subprocess.run(['/usr/bin/open', report.as_uri()], check=True)
        return
    with os.fdopen(os.open(STORE/'launcher.lock', os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600), 'w') as gate:
        fcntl.flock(gate, fcntl.LOCK_EX | fcntl.LOCK_NB)
        flow = Handoff(Mac(paths), STORE/'handoff.json')
        if choice == '4':
            flow.preflight(capture_mode=capture_option(flow.host))
            print('发行物、原服务、队列与锁已核实。未启动测试或切换服务。')
            return
        if choice in ('2', '5'):
            only = choice == '5'
            if only:
                check_exploration_bundle(flow.host)
            if args and args[0] == '--explore-once':
                run_once(flow)
            elif args:
                flow.start(lambda: input('专用服务已就绪。结束后按回车归还。'), explore_only=True)
            else:
                if not only:
                    check(input('确认原启动规格一致、已关闭其他客户端且独占使用，输入 TEST：') == 'TEST', '已取消')
                flow.start(lambda: interact(only), explore_only=only)
        else:
            flow.recover()
        print('已核对原服务、进程、版本和锁。')


if __name__ == '__main__':
    try:
        main(sys.argv[1:])
    except Hold as exc:
        sys.exit(str(exc))
    except (Exception, KeyboardInterrupt):
        sys.exit('交接未确认。请核对本机环境与记录；无自动重试。')
