"""Offline check of one independently reviewed, pre-activation session failure.

An approved digest covers the complete private snapshot, including the log
generation and the two on-device checks. Neither an HTTP 500 nor a 'creating'
marker can authorize a handoff. Never write to the original queue or log.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat

STORE = Path.home() / 'Library/Application Support/ATW-Mac-Start'
APPROVED = '88e5ed15d3e371df3506df97c68029644dba89d89cd1706dcbeb0af1957d0f8f'
SOURCE = 'd0395c0f2ae3356c39494101ef857c9ce208d69c'
BUNDLE = '15b0789457b9a7b64b5d7552830c563c124b26e12d0a2f889dc802f66c314d16'
ABORT = b'--> POST /session -\n<-- POST /session 500 -\n'


def _check(ok):
    if not ok:
        raise ValueError('未建会的独立证据不一致')


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()


def _sha(data):
    return sha256(data).hexdigest()


def _identity(path, *, directory=False):
    info = path.lstat()
    _check(path.resolve(strict=True) == path and info.st_uid == os.getuid())
    if directory:
        _check(stat.S_ISDIR(info.st_mode))
    else:
        _check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    return [info.st_dev, info.st_ino]


def _raw(path):
    before = _identity(path)
    data = path.read_bytes()
    _check(before == _identity(path))
    return data


def _document(path):
    raw = _raw(path)
    value = json.loads(raw)
    _check(type(value) is dict and _encoded(value) == raw)
    return value


def _proof():
    path = STORE/'paired-abort-v1.json'
    data = _raw(path)
    _check(_sha(data) == APPROVED and stat.S_IMODE(path.stat().st_mode) == 0o600)
    doc = json.loads(data)
    _check(data == _encoded(doc) and set(doc) ==
           {'schema', 'key', 'root', 'lock', 'handoff', 'driver_log', 'files', 'observations', 'scoped_instrumentation_absent'})
    _check(doc['schema'] == 1 and doc['observations'] == [0, 0, 0, 0, None, 0, 2, 2]
           and doc['scoped_instrumentation_absent'] is True
           and re.fullmatch('ex-[a-f0-9]{16}', doc['key']))
    state = doc['handoff']
    _check(state['phase'] == 'console' and state['explore_only'] is True
           and state['capture_mode'] == 'paired-v1' and state['inode'] == doc['lock']
           and re.fullmatch('[0-9a-f]{32}[.]log', state['log']))
    return doc


def _review_log(doc):
    path = STORE/doc['handoff']['log']
    data = _raw(path)
    _check(_identity(path)+[len(data), _sha(data)] == doc['driver_log'])
    # The loader reports the same verified driver path at startup and
    # again inside each POST. Only those exact duplicate imports are inert.
    lines = data.decode().splitlines()
    _check(data.endswith(b'\n') and len(lines) in (12, 14))
    if len(lines) == 14:
        _check(lines[5] == lines[12] and lines[5] in lines[:4]
               and lines[5].startswith('[Appium] Requiring driver at '))
        del lines[12], lines[5]
    _check(lines[-2:] == ABORT.decode().splitlines())
    lines = lines[:-2]
    _check(len(lines) == 10 and set(lines[:4]) >= {
        'ATW_CAPTURE_DRIVER_8_7_3_READY_V1', 'Welcome to Appium',
        'Appium REST http interface listener started'}
        and sum(s.startswith('[Appium] Requiring driver at ') for s in lines[:4]) == 1)
    match = re.fullmatch(r'New driver session created successfully, session ([a-f0-9-]{32,40})', lines[5])
    _check(match)
    sid = match[1]
    _check(lines[4:] == ['--> POST /session -', lines[5], '<-- POST /session 200 -',
                         '--> DELETE /session/'+sid+' -', 'Removing session '+sid+' from session list',
                         '<-- DELETE /session/'+sid+' 200 -'])
    return path, data


def _supplement(root, key, files, task):
    base = root/'.unlaunched-v1'
    if not os.path.lexists(base):
        return
    _identity(base, directory=True)
    folder = base/key
    claim = base/(key+'.claim.json')
    _check(set(base.iterdir()) == {claim, folder})
    _identity(folder, directory=True)
    job = _document(folder/'task.json')
    receipt = _document(claim)
    _check(receipt == dict(schema=1, key=key, submission_sha256=files['submission.json'],
          original_task_sha256=files['task.json'], original_files_sha256=_sha(_encoded(files)),
          bundle_sha256=BUNDLE, started=job['started']))
    _check(job['key'] == job['id'] == key and job['revision'] == job['commit'] == SOURCE
           and job['started'] >= task['ended'] and job['ended'] >= job['started']
           and job['status'] in ('completed', 'insufficient', 'failed', 'blocked', 'stopped')
           and job['restored'] is True and job['cleanup'] == 'confirmed'
           and not job.get('active') and not job.get('checking')
           and job['submission_sha256'] == _sha(_raw(folder/'submission.json')) == files['submission.json']
           and all(job[k] == task[k] for k in ('origin', 'profile', 'queued', 'capture_mode', 'package',
                                              'operator_sha256', 'manifest', 'device_key', 'target')))
    marker = _document(folder/'session.private.json')
    run = _document(folder/'run.json')
    _check(set(marker) == {'closed', 'at'} and marker['closed'] is True and run['sessions']
           and all(s['cleanup'] == 'confirmed' for s in run['sessions']))


def _verify(folder, doc):
    key = doc['key']
    root = folder.parents[1]
    _check(folder == root/'clone-v1'/key and _identity(root, directory=True) == doc['root']
           and _identity(root/'device.lock') == doc['lock'])
    _identity(folder, directory=True)
    files = {p.name: _sha(_raw(p)) for p in folder.iterdir()}
    _check(files == doc['files'] and not {'actions.json', 'stop', 'frozen.json'} & set(files)
           and not any(name.endswith(('.png', '.xml')) for name in files))
    task = _document(folder/'task.json')
    origin = _document(folder/'submission.json')
    run = _document(folder/'run.json')
    marker = _document(folder/'session.private.json')
    _check(task['revision'] == task['commit'] == SOURCE and task['key'] == task['id'] == key
           and task['origin'] == 'console' and task['profile'] == 'explore'
           and task['capture_mode'] == 'paired-v1' and task['restored'] is True
           and task['status'] == 'blocked' and task['worker_exit'] == 1 and task['exit_code'] == 2
           and task['cleanup'] == 'unknown' and not task.get('active') and not task.get('checking')
           and task['submission_sha256'] == files['submission.json'] and origin['status'] == 'queued'
           and all(task[k] == origin[k] for k in ('key', 'id', 'origin', 'profile', 'queued', 'package',
                       'capture_mode', 'build', 'revision', 'commit', 'manifest', 'operator_sha256')))
    _check(set(marker) == {'creating'} and task['started'] <= marker['creating'] <= task['ended']
           and run['phase'] == '失败' and run['error'] == 'RemoteError' and run['actions'] == 0
           and run['states'] == {} and all(run[k] == [] for k in ('events', 'sessions', 'frames', 'entries')))
    _supplement(root, key, files, task)
    return _review_log(doc)


def confirmed_abort(folder):
    try:
        _verify(Path(folder), _proof())
        return True
    except (OSError, TypeError, KeyError, ValueError, IndexError, RuntimeError):
        return False


def reviewed_abort(root, log, raw):
    if not os.path.lexists(STORE/'paired-abort-v1.json'):
        return None
    doc = _proof()
    path, data = _verify(Path(root)/'clone-v1'/doc['key'], doc)
    if path != log:
        return None
    _check(raw == data)
    lines = raw.splitlines(keepends=True)
    return b''.join(lines[:11]+[lines[12]]) if len(lines) == 14 else raw[:-len(ABORT)]


def fresh_handoff(folder):
    """No continuation on the unidentified or failed driver generation."""
    doc = _proof()
    _verify(Path(folder), doc)
    before = doc['handoff']
    state = _document(STORE/'handoff.json')
    _check(state['phase'] == 'console' and state['capture_mode'] == 'paired-v1'
           and state['explore_only'] is True and state['log'] != before['log']
           and re.fullmatch('[0-9a-f]{32}[.]log', state['log'])
           and state['driver'] != before['driver'] and state['console'] != before['console']
           and all(before[k] == state[k] for k in ('scope','inode','alias','original')))
    records = []
    for path in STORE.glob('handoff-restored-*.json'):
        data = _raw(path)
        if path.name != 'handoff-restored-'+_sha(data)+'.json':
            continue
        retired = json.loads(data)
        if retired.get('log') == before['log']:
            records.append(retired)
    _check(len(records) == 1 and records[0]['phase'] == 'restored'
           and all(before[k] == records[0][k] for k in ('scope','inode','driver','console','log')))
    data = _raw(STORE/state['log'])
    _check(b'/session' not in data and b'ATW_CAPTURE_AUDIT_INVALID' not in data
           and data.splitlines().count(b'ATW_CAPTURE_DRIVER_8_7_3_READY_V1') == 1)
    return True
