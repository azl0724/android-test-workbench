"""Local read-only review packet. No identifiers, raw UI, model prose or exception text."""
import json
from pathlib import Path
import re
import sys

from ..blind.common import read, require, sha
from . import deputy, pair_verify
from .paired import STAGES, VERSION, prepare, submission


def review(folder):
    folder = Path(folder)
    task = read(folder/'task.json')
    submission(task, folder)
    require(task['key'] == folder.name and task['origin'] == 'console'
            and task['version'] == VERSION and task['profile'] == 'paired'
            and (task['status'], task['exit_code']) in
            (('verified', 0), ('failed', 1), ('blocked', 2)), '任务未完结')
    revision = task['revision']
    require(re.fullmatch(r'[0-9a-f]{40}|checkout', revision), '版本标识无效')
    before = sha((folder/'task.json').read_bytes())
    pinned = revision != 'checkout' and prepare().items() <= task.items()
    business = pair_verify.verify(folder, console=True)
    model = deputy.verify(folder)
    output = dict(schema='console-review-v1', revision=revision, version=VERSION, pinned=pinned,
                  verdict=task['status'], pair_exit=business, deputy_exit=model,
                  png=len(list(folder.glob('frame-*.png'))), xml=len(list(folder.glob('frame-*.xml'))),
                  task_sha256=before)
    if not business:
        rows = read(folder/'cases.json')['cases']
        sessions, frames = read(folder/'sessions.json'), read(folder/'frames.json')
        output.update(plan_sha256=task['plan_sha256'], apk_sha256=task['apk_sha256'],
                      evidence_sha256=sha((folder/'evidence.json').read_bytes()))
        for key in ('plan_sha256','apk_sha256'):
            require(re.fullmatch('[0-9a-f]{64}', output[key]), '摘要格式错误')
        for stage, session in zip(STAGES, sessions):
            points = [[int(row[stage][side]['name'][6:]) for side in ('before','after')]
                      for row in rows]
            output[stage] = dict(steps=points, passed=len(points),
                                 pairs=sum(f['session'] == session['alias'] for f in frames),
                                 restored=session['restored'], removed=session['fixture']['absent_after'],
                                 closed=session['cleanup'] == 'confirmed')
    if not model:
        receipt = read(folder/'deputy.json')
        output.update(input_sha256=receipt['input_sha256'], output_sha256=receipt['output_sha256'],
                      receipt_sha256=sha((folder/'deputy.json').read_bytes()))
    require(sha((folder/'task.json').read_bytes()) == before, '任务变化')
    return output, (0 if pinned and business == model == 0 else 2)


def main(argv):
    try:
        path, = argv
        result, code = review(path)
        print(json.dumps(result, separators=(',', ':'), sort_keys=True))
        return code
    except Exception:
        print('无法核对提交或原件，请在本机检查任务目录。', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
