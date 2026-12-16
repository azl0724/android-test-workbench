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
