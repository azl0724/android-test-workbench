"""Re-read this task's receipts and raw pairs. No device commands, no history import."""
from datetime import datetime
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

from ..blind.common import read, require, sha
from . import controls, lifecycle, queue, report, picker_scan, verify as legacy
from types import SimpleNamespace
from .audit import _get, _png
from .paired import STAGES, VERSION, program, submission
from .paired_port import (DEFAULTS, H, _confirm_picker, _loading_picker, _picker_reference,
                          _logo, _options, _probe, _row, _stop, by_id,
                          check_available, deletion_confirmation, home, tasks)
from .port import ADD, HOST, PROBE, LABEL, NAME, nodes, picker


def _frames(folder, sessions):
    frames = read(folder/'frames.json')
    lookup, inodes = {}, set()
    aliases = [s['alias'] for s in sessions]
    last = 0
    for i, frame in enumerate(frames, 1):
        stem = f'frame-{i:05d}'
        order = aliases.index(frame['session'])
        require(order >= last and frame['name'] == stem and frame['front'] in (HOST, PROBE),
                '帧序列或前台不符')
        last = order
        for ext in ('xml', 'png'):
            name = stem+'.'+ext
            data = _get(folder, name)
            stat = (folder/name).stat()
            identity = (stat.st_dev, stat.st_ino)
            require(identity not in inodes and sha(data) == frame[ext], '原件复用或摘要不符')
            inodes.add(identity)
            if ext == 'png':
                _png(data)
            else:
                require(b'<!DOCTYPE' not in data and ET.fromstring(data).tag == 'hierarchy', '无效界面结构')
        lookup[stem] = frame
    for ext in ('xml', 'png'):
        require({p.stem for p in folder.glob('*.'+ext)} == set(lookup), '帧数量异常')
    return lookup


def _action_chain(actions, points, lookup):
    # The warning names no target. Both the frames and dispatched actions
    # must be contiguous from the new card through the single confirmation.
    for a, b in (('delete_row','delete_menu'), ('delete_menu','delete_dialog'),
                 ('delete_dialog','removed')):
        require(int(points[a]['name'].split('-')[-1])+1 == int(points[b]['name'].split('-')[-1]),
                '删除证据不连续')
    require(actions and all(a.get('acknowledged') is True for a in actions), '动作未确认')
    ids = [a['action'] for a in actions]
    require(set(ids) <= {'activate','tap','back','scroll','select','create','open_clone','marker',
                         'stop','clear_marker','long_press','delete','confirm_delete'}, '存在未知动作')
    require(ids.count('open_clone') == ids.count('marker') == 2, '缺少双次打开或输入')
    ordered = [datetime.fromisoformat(a[t]) for a in actions for t in ('sent_at', 'ended_at')]
    require(ordered == sorted(ordered), '动作次序异常')
    for label, first, last in (('open_clone','created','opened'), ('marker','opened','saved'),
                               ('open_clone','stopped','reopened'), ('marker','reopened','clear_input')):
        lo, hi = (datetime.fromisoformat(lookup[points[k]['name']]['at']) for k in (first,last))
        hits = [i for i, a in enumerate(actions) if a['action'] == label
                and lo <= ordered[2*i] <= ordered[2*i+1] <= hi]
        require(len(hits) == 1, '打开或输入与帧不符')
        if first == 'opened':
            i = hits[0]+1
            require(ids[i:i+1] == ['tap'] and ordered[2*i+1] <= hi, '缺少保存动作')
    require(ids.count('long_press') == 1, '缺少唯一长按动作')
    menu_at = ids.index('long_press')
    require(ids[menu_at:menu_at+3] == ['long_press', 'delete', 'confirm_delete'],
            '单项删除经过其他操作')
    for label, a, b in (('select','preselect','selected'), ('create','options','created'),
                         ('stop','running','stopped'), ('clear_marker','clear_input','cleared'),
                         ('long_press','delete_row','delete_menu'), ('delete','delete_menu','delete_dialog'),
                         ('confirm_delete','delete_dialog','removed')):
        hits = [event for event in actions if event['action'] == label]
        require(len(hits) == 1, '关键动作缺失或重复')
        left, right = [lookup[points[k]['name']]['at'] for k in (a,b)]
        require(datetime.fromisoformat(left) <= datetime.fromisoformat(hits[0]['sent_at'])
                <= datetime.fromisoformat(hits[0]['ended_at']) <= datetime.fromisoformat(right),
                '动作时间与证据不匹配')


def _baseline_entry(folder, points, lookup, actions, step, add, scan, inventory, xml, reference):
    """Bind the add tap, any transient view, both full reads and return to L01."""
    def number(proof):
        require(set(proof) == {'name', 'xml', 'png'}, '选择页原件摘要不全')
        return int(proof['name'].split('-')[-1])

    def raw(proof):
        xml(proof)
        return _get(folder, proof['name'] + '.xml').decode()

    start = number(points['baseline'])
    alias = lookup[points['baseline']['name']]['session']
    added = number(points['baseline_add'])
    entered = number(points['baseline_picker'])
    final = number(scan[-1])
    backs = added - number(points['initial_tasks'])
    transient = 'baseline_loading' in points
    require(points['baseline'] == step['before'] and 'abort_home' not in points
            and 'abort_original' not in points and number(points['initial_tasks']) == start + 2
            and backs in (1, 2) and entered == added + 1 + transient
            and [number(p) for p in scan] == list(range(entered + 1, final + 1))
            and final + 2 == number(points['original']) and final + 3 == number(step['after'])
            and final + 4 == number(add['before']) and final + 5 == number(add['after']),
            '安装前选择页证据不连续')
    home_ns = xml(points['baseline_add'])
    require(home(home_ns) == home(xml(points['baseline'])) == home(xml(add['before'])),
            '添加前首页或清单不符')
    for proof in (points['baseline_add'], add['before']):
        page = raw(proof)
        controls._resolve(page, by_id(xml(proof), ADD), 'tap', None, lambda text: text == page)
    picker(xml(points['baseline_picker']))
    records = [f for f in lookup.values() if f['session'] == alias]
    require(records[0]['name'] == points['baseline']['name'], '会话起点不符')
    def at(offset):
        return xml({k: records[offset][k] for k in ('name', 'xml', 'png')})

    for i in ((1, 3) if backs == 2 else (1,)):
        require(by_id(at(i), H+'ll_task').get('enabled') == 'true', '任务入口帧不符')
    require(home(at(final + 1 - start)) == home(home_ns), '选择页返回后首页不符')
    times = [datetime.fromisoformat(f['at']) for f in records]
    # Each action must lie between its adjacent observations. There is no
    # dispatch slot between add and the complete, independently scanned list.
    sequence = ['activate', 'tap', 'tap'] + ['back'] * backs + ['tap']
    slots = list(range(len(sequence)))
    if len(scan) == 1:
        sequence += ['back', 'activate', 'activate', 'tap']
        slots += [final + i - start for i in (1, 2, 3, 5)]
        following = actions[len(sequence)]
        require(following['action'] in ('back', 'scroll')
                and datetime.fromisoformat(following['requested_at']) >= times[slots[-1]],
                '安装前后存在额外操作')
    for item, kind, i in zip(actions[:len(sequence)], sequence, slots, strict=True):
        requested, sent, ended = (datetime.fromisoformat(item[k])
                                  for k in ('requested_at', 'sent_at', 'ended_at'))
        require(set(item) == {'action', 'requested_at', 'sent_at', 'ended_at', 'acknowledged'}
                and item['action'] == kind and (not i or times[i-1] <= requested)
                and requested <= sent <= ended <= times[i], '选择页动作或时间与对应帧冲突')
    entry, scanned = raw(points['baseline_picker']), raw(scan[0])
    if transient:
        loading = points['baseline_loading']
        require(number(loading) == added + 1 and reference and len(scan) == 1
                and isinstance(inventory, picker_scan._HeadedList), '缺少首轮对照或复测双证据')
        window = _loading_picker(raw(loading), reference)
        _confirm_picker(entry, reference, window)
        _confirm_picker(scanned, reference, window)
    return _picker_reference(entry, scanned, inventory)


def _proofs(folder, session, lookup, rows, start, closed, reference=None):
    stage, token, alias = session['stage'], session['token'], session['alias']
    phase = folder / stage
    trace = read(phase/'observations.json')
    require([event['op'] for event in trace] == list(lifecycle.OPS), '观察回执不完整')

    class Recorded:
        session = alias
        paired = True

        def perform(self, op, value):
            require(value == token, '标记不一致')
            return trace[lifecycle.OPS.index(op)]

    checked = lifecycle.run(Recorded(), token)
    require(checked == read(phase/'chain.json'), '重算断言不符')
    points = read(phase/'witnesses.json')
    name = session['clone_name']
    require(name in DEFAULTS and trace[3]['facts']['clone'] == name, '新增项名称无效')

    def xml(proof, front=HOST):
        frame = lookup[proof['name']]
        require(frame['session'] == alias and frame['front'] == front and proof.items() <= frame.items(),
                '跨会话或夹具前台冲突')
        ns = nodes(_get(folder, proof['name']+'.xml').decode(), picker_inventory=True)
        if front == PROBE:
            require(all(n.get('package') == PROBE for n in ns), '原应用窗口不独立')
        return ns

    previous = ''
    for case, row in zip(checked, rows):
        obs = case['first']
        require(obs and obs['passed'] and row[stage] == obs and row['status'] == 'verified'
                and row['id'] == case['id'], '步骤证据或断言不一致')
        require(previous <= obs['before']['name'] < obs['after']['name'], '步骤证据顺序不符')
        previous = obs['after']['name']
        xml(obs['before'], PROBE if row['id']=='L10' else HOST)
        xml(obs['after'], PROBE if row['id']=='L09' else HOST)

    def after(i, package=HOST):
        return xml(rows[i-1][stage]['after'], package)

    def witness(key):
        return xml(points[key], PROBE if key in ('original', 'isolated', 'final_original') else HOST)

    order = ('baseline', 'initial_tasks', 'original', 'preselect', 'selected', 'options', 'created', 'opened',
             'saved', 'isolated', 'running', 'stopped', 'reopened', 'clear_input', 'cleared', 'delete_row', 'delete_menu',
             'delete_dialog', 'removed', 'final_tasks', 'final_original', 'final_home')
    names = [points[key]['name'] for key in order]
    require(names == sorted(set(names)), '业务中间帧顺序不符')
    for key in order:
        witness(key)
    for step, key in ((3,'selected'), (4,'created'), (6,'opened'), (7,'saved'), (9,'isolated'),
                      (10,'reopened'), (11,'final_home')):
        require(points[key] == rows[step-1][stage]['after'], '关键证据未绑定到步骤')
    original = home(witness('baseline'))
    check_available(original, token)
    require(name not in original and home(after(1)) == original == home(witness('removed'))
            == home(after(11)), '首页清单未还原')
    deletion_confirmation(witness('delete_dialog'), name, original, menu=witness('delete_menu'))
    picker(after(2))
    prior = picker_scan.listed(witness('preselect'))
    picker(prior)
    require(sum(n.get('resource-id') == NAME and n.get('text') == LABEL for n in prior) == 1,
            '选择前缺少唯一目标行')
    # Reparse the actual pre-install, post-install and reopened picker traces.
    class PickerReplay:
        def __init__(self, frames):
            self.frames = list(frames)
            self.phone = self

        def _sample(self):
            frame = self.frames.pop(0)
            self.ns = xml(frame)
            self.view = SimpleNamespace(front=HOST, barrier='', xml=self.source_xml(frame))

        def source_xml(self, frame):
            return _get(folder, frame['name']+'.xml').decode()

        def source(self):
            return self.view.xml

        def front(self):
            return HOST

        def action(self, *_):
            require(self.frames, '滑动后缺帧')

    scans = read(phase/'picker.json')
    frames = [p['name'] for scan in scans for p in scan]
    require(frames == sorted(set(frames)) and scans[-1][-1] == points['preselect']
            and scans[0][-1]['name'] < points['original']['name'] < scans[1][0]['name'],
            '安装前后采样不符')
    before, post, selected = [PickerReplay(scan) for scan in scans]
    inventory = picker_scan.scan(before)
    picker_scan.choose(selected, inventory, picker_scan.scan(post))
    require(not (before.frames or post.frames or selected.frames), '选择页出现未核对记录')
    for ns in (after(3), witness('options')):
        _options(ns, token)
        require(by_id(ns, H+'et_name').get('text') == name, '配置名不一致')
    for ns in (after(4), after(5), after(8), witness('delete_row')):
        require(home(ns) == sorted(original+[name]), '不是唯一新增项')
        _logo(_row(ns, name))

    opened, empty = _probe(after(6))
    saved, value = _probe(after(7), 'SAVED', token)
    reopened, persisted = _probe(after(10))
    require(empty == 'EMPTY' and opened == saved != reopened and value == persisted == token
            and _probe(witness('clear_input'), entered=token) == (reopened, token)
            and _probe(witness('cleared'), 'CLEARED') == (reopened, 'EMPTY'), '写入、重开或清除不符')
    originals = [_probe(witness(k)) for k in ('original', 'isolated', 'final_original')]
    require(all(m == 'EMPTY' and pid not in (opened, reopened) for pid, m in originals),
            '原应用与分身未隔离')
    initial = tasks(witness('initial_tasks'))
    running = tasks(witness('running'))
    _stop(_row(witness('running'), name, original))
    stopped = tasks(witness('stopped'))
    require(set(initial) <= set(original) and running == sorted(initial+[name]) and stopped == initial
            and tasks(witness('final_tasks')) == stopped, '任务停止或最终任务清单变化')

    actions = read(phase/'actions.json')
    _action_chain(actions, points, lookup)
    times = [datetime.fromisoformat(a[t]) for a in actions
             for t in ('requested_at', 'sent_at', 'ended_at')]
    require(times == sorted(times) and start <= times[0] <= times[-1] <= closed, '动作次序或会话时间异常')
    entry = _baseline_entry(folder, points, lookup, actions, rows[0][stage], rows[1][stage], scans[0],
                            inventory, xml, reference)
    return ((original, initial), {opened, reopened},
            {points[k]['png'] for k in ('opened','saved','reopened')}, entry)


def check(folder, *, running=False):
    task = read(folder/'task.json')
    submission(task, folder)
    sessions = read(folder/'sessions.json')
    index = read(folder/'evidence.json')
    require(task['key'] == folder.name and task['profile'] == 'paired' and task['version'] == VERSION
            and task['cleanup'] == 'confirmed' and task['restored'] is True
            and task['phase'] == 'replay' and task['build'] == queue.build(), '任务版本或清理不符')
    payload = report.verify_exports(folder)
    rows = payload['cases']
    require(payload['target'] == HOST and legacy.plan(rows) == program() == read(folder/'frozen.json')
            and sha(_get(folder,'frozen.json')) == task['plan_sha256'], '任务计划不符')
    (legacy._running if running else legacy._finished)(folder, task, rows)
    require(all(task[k] == index[k] for k in ('key','profile','build','plan_sha256','apk_sha256','submission_sha256','origin'))
            and index['bindings'] == [b for s in STAGES for b in queue.bindings(rows,s)]
            and index['files'] == {str(p.relative_to(folder)):sha(_get(p.parent,p.name))
                                   for s in STAGES for p in (folder/s).glob('*.json')}
            and index['frames'] == sha(_get(folder,'frames.json'))
            and index['sessions'] == sha(_get(folder,'sessions.json')), '证据索引不符')
    require([s['stage'] for s in sessions] == list(STAGES) and len({s['token'] for s in sessions}) == 2
            and len({s['alias'] for s in sessions}) == 2, '缺少两个独立会话')
    lookup = _frames(folder, sessions)
    results = []
    host = sessions[0]['fixture']['host_uid']
    require(type(host) is int and host > 0, '宿主身份未确认')
    start = datetime.fromisoformat(task['started'])
    for s in sessions:
        phase = folder/s['stage']
        rec = s['fixture']
        release = read(phase/'session.private.json')
        closed = datetime.fromisoformat(release['at'])
        times = [datetime.fromisoformat(f['at']) for f in lookup.values() if f['session'] == s['alias']]
        require(times and times == sorted(times) and start <= times[0] <= times[-1] <= closed,
                '帧序列越过任务或会话时间边界')
        require(s['cleanup'] == 'confirmed' and s['restored'] is True
                and release.get('closed') is True
                and all(s[k] == task[k] for k in ('key','build','plan_sha256','device_key'))
                and re.fullmatch('[a-f0-9]{18}', s['alias'])
                and rec == read(phase/'fixture.json') and rec['sha256'] == task['apk_sha256']
                and type(rec['uid']) is int and rec['uid'] > 0
                and type(rec['host_uid']) is int and rec['host_uid'] == host != rec['uid']
                and rec['uid'] // 100000 == host // 100000
                and rec['uid_verified'] is True
                and all(rec[k] is True for k in ('absent_before','installed','removed','absent_after')),
                '设备、测试包或会话清理未确认')
        results.append(_proofs(folder, s, lookup, rows, start, closed, results[0][3] if results else None))
        start = closed
    require(running or start <= datetime.fromisoformat(task['ended']), '会话晚于任务结束')
    a, b = results
    require(a[0] == b[0] and a[1].isdisjoint(b[1]) and a[2].isdisjoint(b[2])
            and len(a[2]) == len(b[2]) == 3, '两轮基线不符或复用了进程和原件')


def verify(folder, *, console=False):
    try:
        folder = Path(folder)
        check(folder)
        if console:
            require(read(folder/'task.json')['origin'] == 'console', '缺少界面提交回执')
        return 0
    except Exception:
        return 2


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='只读复核配对任务，不连接手机')
    parser.add_argument('--console', action='store_true', help='额外要求从工作台界面提交')
    parser.add_argument('folder', type=Path)
    args = parser.parse_args()
    result = verify(args.folder, console=args.console)
    if not result:
        task = read(args.folder/'task.json')
        print(f"{task['version']}  {task['revision']}  {task['origin']}  "
              f"11/11 + 11/11  {len(read(args.folder/'frames.json'))} 对原件  清理已确认")
    else:
        print('证据不足或校验未通过，未连接设备。', file=sys.stderr)
    sys.exit(result)
