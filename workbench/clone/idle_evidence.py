"""Read-only proof of an aborted, activation-only preflight.

This is not a restoration verdict. The historical task remains blocked. A
separate local decision is required after checking the driver's session log.
This module also runs beside the isolated Mac launcher, without project imports.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import sys

HOST = 'com.pengyou.cloneapp'
ARTIFACTS = 'cases.json report.html features.xlsx frames.json sessions.json evidence.json'.split()
FIRST = 'actions.json chain.json fixture.json picker.json session.private.json witnesses.json'.split()


def check(ok):
    if not ok:
        raise ValueError('受阻任务的未变更证据不完整')


def raw(path):
    info = path.lstat()
    check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    return path.read_bytes()


def digest(path):
    return sha256(raw(path)).hexdigest()


def read(path):
    return json.loads(raw(path))


def proof(folder):
    check(folder.parent.name == 'clone-v1' and re.fullmatch('ui-[0-9a-f]{16}', folder.name))
    for path in (folder.parent, folder, folder/'first', folder/'deputy'):
        check(stat.S_ISDIR(path.lstat().st_mode))
    check(not os.path.lexists(folder/'replay') and not os.path.lexists(folder/'stop'))
    task = read(folder/'task.json')
    key = digest(folder/'task.json')
    # Only the audited preflight code path is eligible, never another build.
    check(task['version'] == '0.3.0-preview.1'
          and task['revision'] == 'e0b0da5dcc2df24d337c96b3f2bd676afd8c0b7f'
          and task['build'] == '6fadd9ec75033eda5e870ebc6f4ebaa6009339d39bed3986c07dad9b481e03db'
          and task['operator_sha256'] == '8c3c6072622e4333bb6ba4805c2b79b0802cbbc8cbe7d03b99fc465aeb9abaf4')
    check(task['key'] == folder.name and task['profile'] == 'paired' and task['origin'] == 'console'
          and task['phase'] == 'first' and task['status'] == 'blocked' and task['exit_code'] == 2
          and task['restored'] is False and task['cleanup'] == 'confirmed' and task.get('ended')
          and not task.get('checking') and not task.get('active')
          and task['error'] == '清理或还原未确认')
    check(task['submission_sha256'] == digest(folder/'submission.json')
          and task['plan_sha256'] == digest(folder/'frozen.json')
          and task['artifacts'] == {n: digest(folder/n) for n in ARTIFACTS})
    submission = read(folder/'submission.json')
    check(submission['status'] == 'queued' and submission['exit_code'] == 2
          and all(submission[k] == task[k] for k in
                  'key queued version revision profile origin operator_sha256 build apk_sha256'.split()))
    index = read(folder/'evidence.json')
    check(not index['bindings'] and index['sessions'] == task['artifacts']['sessions.json']
          and index['frames'] == task['artifacts']['frames.json']
          and all(index[k] == task[k] for k in
                  'profile origin key build plan_sha256 submission_sha256 apk_sha256'.split()))
    first = folder/'first'
    check({p.name for p in first.iterdir()} == set(FIRST) and
          index['files'] == {'first/'+n: digest(first/n) for n in FIRST})
    session, = read(folder/'sessions.json')
    check(session['stage'] == 'first' and session['restored'] is False and session['cleanup'] == 'confirmed'
          and session['clone_name'] is None and all(session[k] == task[k] for k in
                  'key build plan_sha256 device_key'.split()))
    closed = read(first/'session.private.json')
    action, = read(first/'actions.json')
    check(closed['closed'] is True and action['action'] == 'activate'
          and action['acknowledged'] is True and not action.get('cancelled_before_send')
          and task['started'] <= action['requested_at'] <= action['sent_at']
          <= action['ended_at'] <= closed['at'] <= task['ended'])
    fixture = read(first/'fixture.json')
    check(fixture == session['fixture'] and fixture['sha256'] == task['apk_sha256']
          and fixture['absent_before'] is True and fixture['uid'] is None
          and all(fixture[k] is False for k in ('uid_verified', 'installed', 'removed', 'absent_after')))
    rows = read(first/'chain.json')
    check(read(first/'witnesses.json') == {} and read(first/'picker.json') == []
          and rows[0]['reason'] == '缺少唯一可见控件' and len(rows) == 11
          and all(r['id'] == f'L{i:02}' and r['status'] == 'blocked'
                  and r['first'] is None and r['replay'] is None for i, r in enumerate(rows, 1)))
    frame, = read(folder/'frames.json')
    check(frame['session'] == session['alias'] and frame['front'] == HOST
          and frame['name'] == 'frame-00001'
          and {p.name for p in folder.glob('frame-*')} == {'frame-00001.xml', 'frame-00001.png'}
          and all(digest(folder/('frame-00001.'+ext)) == frame[ext] for ext in ('xml', 'png')))
    receipt = read(folder/'deputy.json')
    check(receipt == read(folder/'deputy'/'receipt.json') and receipt['status'] == 'invalid'
          and receipt['task_sha256'] == key and receipt['ended'] and receipt['exit_code'] == 2
          and receipt['client_exit'] == 0 and receipt['tool_calls'] == 0)
    return dict(task_sha256=key, deputy_sha256=digest(folder/'deputy.json'),
                disposition='activation-only-log-reviewed-v1')


def decision(folder, result):
    return folder.parent / ('idle-'+result['task_sha256']+'.json')


def no_change(folder):
    try:
        result = proof(folder)
        path = decision(folder, result)
        return (not path.lstat().st_mode & 0o222 and read(path) == result
                and digest(folder/'task.json') == result['task_sha256'])
    except (OSError, KeyError, TypeError, IndexError, AttributeError, ValueError, RecursionError):
        return False


# Verification only. This one-use review key cannot authorize a device action.
_REVIEWER_KEY = b"""-----BEGIN PUBLIC KEY-----
MIIBojANBgkqhkiG9w0BAQEFAAOCAY8AMIIBigKCAYEAkFb13z0OVDp5orlyBq39
4wrKrxVTlUggyhIidGWLmsoCDOx00x6PJr3UgHK5sYYP2CK/kaE6SAQjkUlibrl6
nP8ht6uz/Ul1tvRGgTL0ZTCoiDqsKTjylUDKXhddK9wuzJTLAMNcSFNHlANfaRlQ
5BZiAdFJYctT8dLnVIAPUW3Tseu1QsgTQuH7HM1gE8Hi9/K886dc2oMf4+DGeDRl
9E8RjIE2Fj5UA5Cnqqobj6c+qMSAOpBeaO+qCiZ9ssK1EwNv4Qr+1PPx4xKD+dgs
K4TJsfnCXy23h/rOL+vu9lEDEz/02GvxMsEumXS5j+VuOHf1XxDoZ5kbNFOwFnba
6Oqy8yBcW86eKOYGhfpsUDMzwMiAWdkz+NKI3pLKBqTM+GYEl2IoREjZV+BhCtrR
CpqAvrJ5OzzReQHgFWojZEB18cf5R80LDGsk/k5FE5YLgvZrpEViuQUCcqlP7SkS
wxCA2MbcCzzEQOXsCSvNFJG4r3zvLdI8H2wF1ZrXx74NAgMBAAE=
-----END PUBLIC KEY-----
"""
_STORE = Path.home()/'Library/Application Support/ATW-Mac-Start'


def _require(ok):
    if not ok:
        raise ValueError('历史还原原件不符')


def _file_identity(path):
    st = path.lstat()
    _require(st.st_uid == os.getuid() and not st.st_mode & 0o022 and
             path.is_absolute() and path.resolve(strict=True) == path)
    return st.st_dev, st.st_ino, st.st_mode


def _bytes(path, length=None):
    st = path.lstat()
    _require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as fp:
        def stamp(x):
            return x.st_dev, x.st_ino, x.st_mode, x.st_size, x.st_mtime_ns, x.st_ctime_ns
        _require(stamp(st) == stamp(os.fstat(fp.fileno())))
        data = fp.read() if length is None else fp.read(length)
        _require(stamp(st) == stamp(os.fstat(fp.fileno())) == stamp(path.lstat()))
        _require(len(data) == (length if length is not None else st.st_size))
        return data


def _inventory(root):
    rows = []
    def visit(path):
        ident = _file_identity(path)
        directory = stat.S_ISDIR(ident[2])
        rows.append([path.relative_to(root).as_posix(), ident,
                     None if directory else sha256(_bytes(path)).hexdigest()])
        if directory:
            before = path.stat().st_mtime_ns
            for child in sorted(path.iterdir()):
                visit(child)
            _require(before == path.stat().st_mtime_ns)
        _require(_file_identity(path) == ident)
    visit(root)
    _require(rows[0][2] is None and any(row[2] for row in rows))
    return rows


def _check_tail(data):
    """Only complete status exchanges and the dedicated driver's normal exit."""
    _require(not data or data.endswith(b'\n'))
    lines = [line.rstrip(' ') for line in data.decode().split('\n') if line.strip(' ')]
    driver = None
    def diagnostic(line):
        nonlocal driver
        found = re.fullmatch(r'\[AppiumDriver@([a-fA-F0-9]{1,16})\] (.+)', line)
        _require(found and driver in (None, found[1]))
        driver = found[1]
        return found[2]

    index = 0
    while index < len(lines) and lines[index] == '[HTTP] --> GET /status':
        _require(index + 4 <= len(lines))
        _require(diagnostic(lines[index+1]) == 'Calling AppiumDriver.getStatus() with args: []')
        response = diagnostic(lines[index+2])
        header = 'Responding to client with driver.getStatus() result: '
        _require(response.startswith(header))
        body = json.loads(response[len(header):])
        _require(isinstance(body, dict) and body.get('ready') is True)
        _require(re.fullmatch(r'\[HTTP\] <-- GET /status 200 [0-9]+(?:\.[0-9]+)? ms - [0-9]+',
                              lines[index+3]))
        index += 4
    if index < len(lines):
        _require(index + 4 == len(lines)
                 and lines[index] == '[Appium] Received SIGTERM - shutting down'
                 and diagnostic(lines[index+1]) == 'There are no active sessions for cleanup'
                 and lines[index+2] == '[HTTP] Closing Appium HTTP server'
                 and re.fullmatch(r'\[HTTP\] Appium HTTP server has been successfully closed after '
                                  r'[0-9]+(?:\.[0-9]+)?ms', lines[index+3]))
    return True


def _attestation(folder, path=None, log=None):
    # The approval covers every byte in both directories and the exact
    # dedicated driver log prefix, including the independent cleanup session.
    task = json.loads(_bytes(folder/'task.json'))
    _require(folder.parent.name == 'clone-v1' and re.fullmatch('ui-[0-9a-f]{16}', folder.name))
    _require(task['version'] == '0.3.0-preview.11'
             and task['revision'] == '88ffb4c966d4dd74434ba780b6c2637451dfd1b0'
             and task['profile'] == 'paired' and task['origin'] == 'console'
             and task['phase'] == 'first' and task['status'] == 'blocked'
             and task['exit_code'] == 2 and task['key'] == folder.name and task['ended']
             and task['restored'] is False and task['cleanup'] == 'unknown'
             and not task.get('active') and not task.get('checking'))
    evidence = _STORE/'reconciled'/folder.name
    receipt = json.loads(_bytes(evidence/'review.json'))
    _require(receipt['decision'] == 'independently-restored-v1'
             and receipt['task'] == sha256(_bytes(folder/'task.json')).hexdigest()
             and re.fullmatch('[a-f0-9]{32}[.]log', receipt['log']))
    handoff = json.loads(_bytes(evidence/'original-handoff.json'))
    _require(handoff['phase'] == 'console' and handoff['log'] == receipt['log']
             and handoff['inode'] == list(_file_identity(folder.parents[1]/'device.lock')[:2])
             and re.fullmatch('[a-f0-9]{64}', handoff['scope']) and handoff['driver'])
    active = json.loads(_bytes(_STORE/'handoff.json'))
    _require(all(handoff[k] == active[k] for k in ('alias','inode','original')))
    if active['log'] == handoff['log']:
        _require(handoff['driver'] == active['driver'] and handoff['scope'] == active['scope'])
    else:
        # A later generation can only follow a full archived return.
        old = dict(handoff, phase='restored')
        archived = False
        for candidate in _STORE.glob('handoff-restored-*.json'):
            content = _bytes(candidate)
            if candidate.name != 'handoff-restored-'+sha256(content).hexdigest()+'.json':
                continue
            record = json.loads(content)
            if all(record.get(k) == old[k] for k in ('scope', 'alias', 'inode', 'driver',
                                                      'original', 'phase', 'log')):
                archived = True
                break
        _require(archived)
    driver = _STORE/receipt['log']
    length = receipt['length']
    _require(type(length) is int and 0 < length <= driver.lstat().st_size)
    _require(path is None or driver == path)
    driver_data = _bytes(driver)
    _require(driver_data.endswith(b'\n'))
    prefix = driver_data[:length]
    _require(len(prefix) == length)
    _check_tail(driver_data[length:])
    _require(prefix.endswith(b'\n') and (log is None or driver_data == log))
    plain = re.sub(r'\x1b\[[0-9;]*m', '', prefix.decode())
    _require(not any(os.path.lexists(folder/name) for name in ('session.private.json', 'replay', 'stop')))
    sid = json.loads(_bytes(folder/'first/session.private.json'))['id']
    _require(re.fullmatch('[a-f0-9-]{32,40}',sid) and
             plain.count('--> DELETE /session/'+sid+' ') == 1)
    _require(receipt['outcome'] == 'independent-cleanup-only'
             and receipt['previous_delete'] == 'unconfirmed'
             and receipt['original_session_gone'] is True
             and receipt['original_marker_verified'] is True
             and receipt['unique_process_restart'] is True
             and receipt['marker_cleared'] is True and receipt['only_test_clone_removed'] is True
             and receipt['inventory_restored'] is True and receipt['original_untouched'] is True
             and receipt['only_temporary_install_removed'] is True)
    close = json.loads(_bytes(evidence/'session.private.json'))
    _require(close.get('closed') is True and 'id' not in close and 'creating' not in close)
    cleaned = receipt['cleanup_session']
    _require(re.fullmatch('[a-f0-9-]{32,40}', cleaned) and cleaned != sid)
    start = '--> DELETE /session/'+cleaned+' '
    done = '<-- DELETE /session/'+cleaned+' 200 '
    _require(plain.count(start) == plain.count(done) == 1
             and plain.index('--> DELETE /session/'+sid+' ') < plain.index(start) < plain.index(done))
    payload = ['independent-restoration-v1', _file_identity(folder.parents[1]),
               _file_identity(folder.parents[1]/'device.lock'), folder.name, _inventory(folder),
               _inventory(evidence), _file_identity(driver), sha256(prefix).hexdigest()]
    return sha256(json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode()).hexdigest(), length


def _verified_signature(folder, digest):
    # The public key is distributed with this source only after independent
    # approval. The signature covers a private manifest of both evidence trees.
    # No key lookup, signer, environment override or general device permission.
    sig_path = _STORE/'reconciled'/(folder.name+'.sig')
    _file_identity(sig_path)
    signature = _bytes(sig_path)
    _require(len(signature) == 384)
    payload = ('atw-offline-restore-v1/' + digest + '\n').encode('ascii')
    with tempfile.TemporaryDirectory(dir='/tmp') as private:
        key = Path(private)/'review.pem'
        sig = Path(private)/'receipt.sig'
        key.write_bytes(_REVIEWER_KEY)
        sig.write_bytes(signature)
        return subprocess.run(['/usr/bin/openssl','dgst','-sha256','-verify',str(key),
                               '-signature',str(sig)], input=payload, env={'LC_ALL':'C'},
                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                               timeout=4).returncode == 0


def _matched(folder, path=None, log=None):
    if not _REVIEWER_KEY:
        return None
    try:
        digest, length = _attestation(folder, path, log)
        if _verified_signature(folder, digest):
            return length
    except (OSError, TypeError, ValueError, RuntimeError, KeyError, IndexError, OverflowError,
            subprocess.SubprocessError):
        pass
    return None


def reconciled(folder):
    return _matched(folder) is not None


def reviewed_prefix(folder, path, raw_log_bytes):
    # A missing or truncated incident log is not a new driver generation.
    # Bind the reviewed log's name and all evidence before distinguishing.
    receipt = json.loads(_bytes(_STORE/'reconciled'/folder.name/'review.json'))
    driver = _STORE/receipt['log']
    if driver != path:
        _require(reconciled(folder) and not path.samefile(driver))
        return None
    size = _matched(folder, path, raw_log_bytes)
    _require(size is not None and len(raw_log_bytes) >= size)
    return size


def main(argv):
    try:
        action, path, task_sha, deputy_sha = argv
        folder = Path(path)
        result = proof(folder)
        check(result['task_sha256'] == task_sha and result['deputy_sha256'] == deputy_sha)
        if action == '--log-reviewed':
            # Exclusive creation only, outside the original bundle of evidence.
            with decision(folder, result).open('xb') as stream:
                os.fchmod(stream.fileno(), 0o400)
                stream.write(json.dumps(result, sort_keys=True).encode())
                stream.flush()
                os.fsync(stream.fileno())
            check(no_change(folder))
        else:
            check(action == '--check')
        print('activation-only, blocked, no business credit')
        return 0
    except (OSError, KeyError, TypeError, IndexError, AttributeError, ValueError, RecursionError):
        print('incomplete evidence or decision already exists')
        return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
