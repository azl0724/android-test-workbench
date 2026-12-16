"""Offline evidence consistency. The queue, not this parser, establishes device origin."""
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET
from ..blind.common import sha, require
from . import report
from .audit import _get, _png, verify_queue


def plan(cases):
    return [{k: row[k] for k in ('id', 'steps', 'expected')} for row in cases]


def _finished(folder, task, rows):
    failed = any(row['status'] == 'failed' for row in rows)
    require(task['status'] == ('failed' if failed else 'verified')
            and task['exit_code'] == int(failed), '任务终态与用例不符')
    started, ended = (datetime.fromisoformat(task[key]) for key in ('started', 'ended'))
    require(started.tzinfo and ended.tzinfo and started <= ended, '任务时间无效')
    names = ('cases.json', 'report.html', 'features.xlsx', 'frames.json', 'sessions.json', 'evidence.json')
    require(task['artifacts'] == {name: sha(_get(folder, name)) for name in names}, '任务摘要不符')


def _running(folder, task, rows):
    require(task['status'] == 'running' and task['exit_code'] == 2 and
            datetime.fromisoformat(task['started']).tzinfo and
            'ended' not in task and 'artifacts' not in task, '任务不在收尾阶段')


def _uncovered(items, old, baseline):
    require(isinstance(items, list), '未覆盖清单格式错误')
    # Old offline fixtures have no inventory and a separate ID space. Never
    # allow that representation for a partially or fully matching B-01 run.
    raw = Path(__file__).parents[1].joinpath('experience', 'index.json').read_bytes()
    require(sha(raw) == baseline['index_sha256'], '历史入口索引变更')
    registry = json.loads(raw)
    known_gaps = set(registry) - set(baseline['verified'])
    if not items:
        controls = set(baseline['unverified']['no_observable_change'])
        require(old.isdisjoint(known_gaps - controls), '缺少原机 26 项未覆盖清单')
        return
    require(old == set(registry), '历史入口集合不符')
    ids = [item['id'] for item in items]
    require(len(ids) == len(set(ids)) and set(ids) == old - set(baseline['verified']),
            '未覆盖清单与历史入口不符')
    expected = baseline['unverified']
    counts = Counter(item['category'] for item in items)
    require(all(counts[k] == expected[k] for k in ('unsafe', 'unknown', 'inputs_or_mutations', 'depth_limit'))
            and [item['id'] for item in items if item['category'] == 'no_observable_change']
            == expected['no_observable_change'], '未覆盖入口分类不符')
    for item in items:
        ref = registry[item['id']]
        require((item['depth'], item['category']) == (ref[2], ref[4]), '入口深度或分类与原件不符')
        shape = item['shape']
        hints = item['counterexamples']
        require(type(item['depth']) is int and item['depth'] >= 0 and
                type(shape['source_count']) is int and shape['source_count'] > 0 and
                all(type(shape[k]) is bool for k in ('text', 'content-desc', 'resource-id', 'child_label')) and
                isinstance(hints, list) and hints and all(isinstance(h, str) and h for h in hints),
                '未覆盖入口记录无效')


def _check(folder, *, queue_required, check_task):
    def read(name):
        return json.loads(_get(folder, name))
    payload = read('cases.json')
    report.validate(payload)
    rows = payload['cases']
    sessions = read('sessions.json')
    index = read('evidence.json')
    # A partial queue must never downgrade to an endpoint-only report.
    queue = (queue_required or 'program_sha256' in index or any('stage' in s for s in sessions)
             or any(p.name in {'frames.json', 'program.json', 'task.json', 'uncovered.json',
                               'first', 'replay'} for p in folder.iterdir()))
    if queue:
        require(report.verify_exports(folder) == payload, '导出内容不符')
        for name in report.CONTRACT['operations']['trace']:
            path = folder / name
            require(not path.parent.is_symlink() and not path.is_symlink() and path.is_file(), '缺少队列证据')
    raw = _get(folder, 'frozen.json')
    require(sha(raw) == index['plan_sha256'] and json.loads(raw) == plan(rows), '用例与封存预期不符')
    aliases = [s['alias'] for s in sessions]
    require(len(aliases) == len(set(aliases)) == len({s['token'] for s in sessions}) == 2
            and all(s['cleanup'] == 'confirmed' and s['alias'] and
                    re.fullmatch('ATW[0-9a-f]{16}', s['token']) for s in sessions), '会话不独立或清理未确认')
    old = {r['id'] for r in rows if r['id'].startswith('F')}
    baseline = report.CONTRACT['baseline']
    require(len(old) == len(index['baseline_ids']) == baseline['tap'] and old == set(index['baseline_ids'])
            and set(baseline['verified'] + baseline['unverified']['no_observable_change']) <= old, '历史入口不全')
    if queue:
        task = read('task.json')
        require(re.fullmatch('[A-Za-z0-9_-]{1,64}', task['key']) and
                re.fullmatch('[0-9a-f]{64}', task['build']) and
                type(task['queued']) is int and task['queued'] > 0, '任务标识无效')
        require(task['phase'] == 'replay' and task['cleanup'] == 'confirmed' and
                task['restored'] is True and type(task['exit_code']) is int and
                'error' not in task and 'identify_timeout' not in task, '任务未确认完成清理和还原')
        check_task(folder, task, rows)
        _uncovered(read('uncovered.json'), old, baseline)
    require({r['id'] for r in rows if r['id'].startswith('L')} == report.CHAIN, '业务步骤不全')
    order = sorted(report.CHAIN)
    require([r['id'] for r in rows if r['id'] in report.CHAIN] == order, '链路顺序错误')
    for alias in aliases:
        require([r['id'] for r in index['bindings'] if r['session'] == alias and r['id'] in report.CHAIN]
                == [r['id'] for r in rows if r['id'] in report.CHAIN and
                    r[('first','replay')[aliases.index(alias)]] is not None], '回执与链路次序不符')
    receipts = {(b['session'], b['id']): b for b in index['bindings']}
    require(len(receipts) == len(index['bindings']), '重复回执')
    frames, uses = {}, {}
    for row in rows:
        for stage, alias in zip(('first', 'replay'), aliases):
            obs = row[stage]
            if obs is None:
                continue
            require(obs['session'] == alias, '会话不对应')
            binding = receipts.pop((alias, row['id']))
            def sequence(side):
                m = re.fullmatch('frame-([0-9]{4,})', obs[side]['name'])
                require(m, '帧编号')
                return int(m[1])
            require(sequence('before') < sequence('after'), '帧顺序')
            for side in ('before','after'):
                proof = obs[side]
                name = proof['name']
                require(binding[side] == proof, '步骤与帧不符')
                category = 'L' if row['id'].startswith('L') else 'entry'
                last = uses.get((category, name))
                if last:
                    require(last[1] == 'after' and side == 'before' and
                            (category != 'L' or int(row['id'][1:]) == int(last[0][1:]) + 1),
                            '无关步骤复用证据')
                uses[category, name] = row['id'], side
                if name in frames:
                    require(frames[name] == (alias, proof), '跨会话复用帧')
                    continue
                xml = _get(folder, name + '.xml')
                image = _get(folder, name + '.png')
                require(sha(xml) == proof['xml'] and sha(image) == proof['png'], '摘要不符')
                require(b'<!DOCTYPE' not in xml and ET.fromstring(xml).tag == 'hierarchy', '层级无效')
                _png(image)
                frames[name] = (alias, proof)
    require(not receipts, '多余回执')
    if any(r['status'] == 'failed' for r in rows):
        return 1
    if any(r['status'] != 'verified' for r in rows if r['id'] in report.CHAIN):
        return 2
    chain = {r['id']: r for r in rows if r['id'] in report.CHAIN}
    for stage, session in zip(('first','replay'), sessions):
        def field(step, name):
            filename = chain[step][stage]['after']['name'] + '.xml'
            root = ET.fromstring(_get(folder, filename))
            values = [n.get('text') for n in root.iter()
                      if n.get('resource-id') == 'dev.workbench.fixture.cloneprobe:id/' + name
                      and n.get('package') in ('dev.workbench.fixture.cloneprobe', report.CONTRACT['target']['package'])
                      and n.get('class') == 'android.widget.TextView' and n.get('displayed') != 'false']
            require(len(values) == 1, '缺少唯一夹具字段')
            return values[0]
        for step in ('L06','L07','L09','L10'):
            expected = 'EMPTY' if step in ('L06','L09') else session['token']
            require(field(step, 'marker') == expected, '隔离或写入证据矛盾')
        opened, saved, restarted = [field(k, 'process_id') for k in ('L06','L07','L10')]
        require(opened == saved != restarted and
                all(re.fullmatch('[0-9a-f]{32}', p) for p in (saved, restarted)), '重开证据矛盾')
    if payload['coverage']['baseline_executed'] <= baseline['executed']:
        return 2
    if queue:
        verify_queue(folder, payload)
    return 0


def _verify(folder, *, queue_required, check_task=_finished):
    try:
        return _check(Path(folder), queue_required=queue_required, check_task=check_task)
    except Exception:
        return 2


def verify(folder: Path) -> int:
    """Check standalone reports or, for queue evidence, the entire capture."""
    return _verify(folder, queue_required=False)


def _before_finish(folder):
    """Only queue.execute uses this while the worker still holds the device lease."""
    return _verify(folder, queue_required=True, check_task=_running)


def main(folder):
    return _verify(folder, queue_required=True)


if __name__ == '__main__':
    sys.exit(main(Path(sys.argv[1])) if len(sys.argv) == 2 else 2)
