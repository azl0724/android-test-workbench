"""Consume one proven, unlaunched preview.18 receipt under the original lease.

This external coordinator never writes the queue or imports the new checkout
into the old worker. A claim survives every failure, including process death.
"""
import argparse
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import sys


LAUNCH_EVIDENCE_SHA256 = '098de38b7d7d97edd684cd0bf5d149d7139ed9707edb556eb67fcfc9ff3aeb61'
EVIDENCE = Path(__file__).resolve().parents[1]/'workbench/clone/launch_evidence.py'
SOURCE = 'd0395c0f2ae3356c39494101ef857c9ce208d69c'
BUNDLE_SHA256 = '15b0789457b9a7b64b5d7552830c563c124b26e12d0a2f889dc802f66c314d16'
MODE = 'paired-v1'


def check(condition):
    if not condition:
        raise ValueError('continuation unavailable')


def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()


def digest(data):
    return sha256(data).hexdigest()


def directory(path):
    check(path.resolve(strict=True) == path and path.is_dir())


def regular(path):
    info = path.lstat()
    check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and path.resolve(strict=True) == path)
    return info


def raw(path):
    regular(path)
    return path.read_bytes()


def inventory(folder):
    directory(folder)
    return {p.name: digest(raw(p)) for p in folder.iterdir()}


def check_bundle(bundle):
    directory(bundle)
    check(raw(bundle/'SOURCE_COMMIT') == (SOURCE + '\n').encode())
    members = {}
    def visit(folder):
        for entry in folder.iterdir():
            if entry.is_dir():
                directory(entry)
                visit(entry)
            else:
                members[entry.relative_to(bundle).as_posix()] = digest(raw(entry))
    visit(bundle)
    check(len(members) == 144 and digest(canonical(members)) == BUNDLE_SHA256)


def confirmed_abort(folder):
    # Evaluate the reviewed bytes once, without importing another workbench.
    source = raw(EVIDENCE)
    check(digest(source) == LAUNCH_EVIDENCE_SHA256)
    module = {'__name__': '_launch_evidence', '__file__': str(EVIDENCE)}
    exec(compile(source, str(EVIDENCE), 'exec', dont_inherit=True), module)
    check(module['confirmed_abort'](folder) is True)
    check(module['fresh_handoff'](folder) is True)


def check_lease(root, fd):
    path = root/'device.lock'
    check(fd >= 3 and os.path.samestat(regular(path), os.fstat(fd)))
    # Even a shared probe must conflict, and the inherited description must
    # already own that lock. Never acquire a free lease or unlock the parent.
    with path.open('rb') as other:
        try:
            fcntl.flock(other, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            pass
        else:
            raise ValueError('missing lease')
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def check_histories(root, original, queue):
    # preview.18's scan stops at its first blocker. Inspect all three layouts
    # under both locks, except only the exact independently reviewed record.
    terminal = {'completed', 'finished', 'verified', 'failed', 'blocked',
                'stopped', 'insufficient', 'passed'}
    for parent in (root, root/'exploration', root/'clone-v1'):
        directory(parent)
        local = parent == root/'clone-v1'
        for folder in parent.iterdir():
            check(not folder.is_symlink())
            if not folder.is_dir() or folder == original:
                continue
            path = folder/'task.json'
            if not os.path.lexists(path):
                check(not local or not re.fullmatch('[A-Za-z0-9_-]{1,64}', folder.name))
                continue
            data = raw(path)
            task = json.loads(data)
            check(task['status'] in terminal and task.get('checking', False) is False
                  and task.get('active', False) is False)
            reviewed = (local and task['status'] == 'blocked' and task.get('restored') is False
                        and task.get('cleanup') == 'unknown' and task.get('version') == '0.3.0-preview.11'
                        and queue.idle_evidence.reconciled(folder))
            check(reviewed or (task.get('cleanup') in (None, 'confirmed', 'not_created')
                  and (task.get('restored', True) is True or
                       (local and task.get('restored') is False and queue.idle_evidence.no_change(folder)))))
            check(not local or queue.sessions_closed(folder, reviewed_first=reviewed))
            check(raw(path) == data)


def sync_dir(folder):
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def create(path, data, mode=0o400):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(fd)
    sync_dir(path.parent)


def original_receipt(folder, exploration):
    task = json.loads(raw(folder/'task.json'))
    submission = raw(folder/'submission.json')
    receipt = json.loads(submission)
    check(task['status'] == 'blocked' and task['cleanup'] == 'unknown'
          and task['worker_exit'] == 1 and task['restored'] is True
          and task['submission_sha256'] == digest(submission)
          and task['capture_mode'] == receipt['capture_mode'] == MODE
          and all(task[k] == receipt[k] for k in ('key', 'id', 'queued', 'package', 'origin',
                                                  'profile', 'commit', 'manifest', 'operator_sha256')))
    check(raw(folder/'run.json') == canonical(dict(exploration.blank(), phase='失败', error='RemoteError')))
    check(not any(os.path.lexists(folder/name) for name in ('actions.json', 'stop', 'frozen.json')))
    return task, submission, receipt


HELPER = 'dev.workbench.uiautomator2.server'
APKS = {
    HELPER: 'ddd516f0a8ad28c371b4f38efa8d1931a1a3d26e866da1fb842e1bb88956b109',
    HELPER+'.test': '3cb6f7ba3b93da83d5464f8ba086061fc0f5eb532540fc181960cb1d707cf0ce'
}


def require_assistants(serial):
    # The paired driver deliberately cannot install anything. Probe cleanup
    # must not silently remove the two packages needed for the real session.
    from workbench.blind.device import adb
    def read(*args):
        return adb('-s', serial, 'shell', *args)
    user = read('am', 'get-current-user')
    check(re.fullmatch('[0-9]+', user))
    for package, expected in APKS.items():
        location = read('pm', 'path', '--user', user, package)
        check(re.fullmatch(r'package:/data/app/[A-Za-z0-9_+~=/.-]+/base[.]apk', location)
              and '..' not in location)
        path = location.removeprefix('package:')
        check(read('sha256sum', path).split() == [expected, path])
    expected = 'instrumentation:'+HELPER+'.test/androidx.test.runner.AndroidJUnitRunner (target='+HELPER+')'
    check(read('pm', 'list', 'instrumentation', HELPER).strip() == expected)
    check(read('am', 'get-current-user') == user)


class Continuation:
    stage = 'arguments'

    def run(self, bundle, root, key, lease_fd):
        check(sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode)
        check(re.fullmatch('ex-[0-9a-f]{16}', key) and not root.is_relative_to(bundle)
              and not bundle.is_relative_to(root))
        directory(root)
        self.stage = 'bundle'
        check_bundle(bundle)
        check(not any(k == 'workbench' or k.startswith('workbench.') for k in sys.modules))
        sys.path.append(str(bundle))
        from workbench.clone import exploration, queue
        from workbench.blind import verify
        check(Path(exploration.ROOT) == bundle)
        self.stage = 'locks'
        check_lease(root, lease_fd)
        lock = root/'clone-v1/queue.lock'
        regular(lock)
        with queue.exclusive(lock) as guard, os.fdopen(lease_fd, 'rb', closefd=False) as lease:
            check(os.path.samestat(regular(lock), os.fstat(guard.fileno())))
            return self.consume(bundle, root, key, lease, exploration, queue, verify)

    def consume(self, bundle, root, key, lease, exploration, queue, verify):
        self.stage = 'evidence'
        folder = root/'clone-v1'/key
        store = root/'.unlaunched-v1'
        destination = store/key
        claim = store/(key + '.claim.json')
        check(not os.path.lexists(store))
        files = inventory(folder)
        confirmed_abort(folder)
        task, submission, receipt = original_receipt(folder, exploration)
        self.stage = 'history'
        check_histories(root, folder, queue)
        started = exploration.now()
        check(task['ended'] <= started)
        job = dict(receipt, submission_sha256=digest(submission), status='running',
                   restored=True, started=started)
        # The original operator hash and the exact sealed queue receipt must
        # match the approved distribution before spending the one claim.
        exploration._check(folder, job, capture_mode=MODE)
        check_bundle(bundle)
        self.stage = 'identity'
        binding, expected = exploration.enrollment(root)
        serial, target = exploration.identify(receipt['package'])
        check(binding == task['device_key'] == digest(serial.encode()) and target == task['target']
              and expected.items() <= target.items())
        check_lease(root, lease.fileno())
        check(inventory(folder) == files)
        confirmed_abort(folder)
        self.stage = 'assistants'
        require_assistants(serial)
        self.stage = 'claim'
        store.mkdir(mode=0o700)
        directory(store)
        check(not store.stat().st_mode & 0o077 and store.stat().st_uid == os.getuid())
        sync_dir(root)
        record = canonical(dict(schema=1, key=key, started=started, bundle_sha256=BUNDLE_SHA256,
                                original_task_sha256=files['task.json'], submission_sha256=digest(submission),
                                original_files_sha256=digest(canonical(files))))
        create(claim, record)
        destination.mkdir(mode=0o700)
        sync_dir(store)
        create(destination/'submission.json', submission)
        create(destination/'task.json', canonical(job), 0o600)
        check(raw(claim) == record and inventory(folder) == files)
        self.stage = 'worker'
        result = exploration.execute_exploration(destination, job, lease, capture_mode=MODE)
        self.stage = 'verify'
        check_bundle(bundle)
        check(inventory(folder) == files and raw(claim) == record and raw(destination/'submission.json') == submission
              and raw(destination/'task.json') == canonical(result) and result['key'] == key)
        status = result['status']
        cleanup = result['cleanup']
        check(status in ('completed', 'failed', 'insufficient', 'blocked', 'stopped')
              and cleanup in ('confirmed', 'unknown', 'not_created') and result['exit_code'] in (0, 1, 2))
        run = json.loads(raw(destination/'run.json'))
        verified = False
        if status in ('completed', 'failed', 'insufficient'):
            verify.verify(destination)
            verified = True
        elif status == 'blocked' and run.get('capture_code') and not run['frames']:
            verify._blocked_launch(destination, result)
            verified = True
        check(type(run['actions']) is int and run['actions'] >= 0)
        return dict(status=status, cleanup=cleanup, verified=verified, sessions=len(run['sessions']),
                    actions=run['actions'], frames=len(run['frames'])), result['exit_code']


class Arguments(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError('invalid arguments')


def main(argv):
    os.umask(0o077)
    job = Continuation()
    try:
        parser = Arguments(allow_abbrev=False)
        parser.add_argument('--bundle', required=True, type=Path)
        parser.add_argument('--root', required=True, type=Path)
        parser.add_argument('--key', required=True)
        parser.add_argument('--lease-fd', required=True, type=int)
        output, code = job.run(**vars(parser.parse_args(argv)))
    except Exception:
        output, code = dict(status='held', stage=job.stage), 2
    print(json.dumps(output, separators=(',', ':')), flush=True)
    return code


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
