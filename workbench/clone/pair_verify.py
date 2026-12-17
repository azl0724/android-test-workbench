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
from .paired_port import (DEFAULTS, H, _check_window, _confirm_picker, _loading_picker, _picker_reference,
                          _logo, _options, _probe, _row, _stop, _texts, by_id,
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
    # Equal millisecond timestamps cannot distinguish the two occurrences.
    for label, occurrence, first, last in (
            ('open_clone', 0, 'created', 'opened'), ('marker', 0, 'opened', 'saved'),
            ('open_clone', 1, 'stopped', 'reopened'), ('marker', 1, 'reopened', 'clear_input')):
        lo, hi = (datetime.fromisoformat(lookup[points[k]['name']]['at']) for k in (first,last))
        i = [i for i, kind in enumerate(ids) if kind == label][occurrence]
        require(lo <= ordered[2*i] <= ordered[2*i+1] <= hi, '打开或输入与帧不符')
        if first == 'opened':
            i += 1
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


def _timeline(folder, records, actions, steps, points, scans, scrolls, xml, original, name, token):
    """Consume one session in capture order. A read can have zero or one dispatch."""
    frames, events = iter(records), iter(actions)
    previous = current = None
    created = sorted(original + [name])

    def sample(kind=None, proof=None, front=HOST):
        nonlocal previous, current
        frame = next(frames, None)
        require(frame is not None, '动作次序缺少对应帧')
        current = {k: frame[k] for k in ('name', 'xml', 'png')}
        if proof is not None:
            require(current == proof, '动作次序与证据帧不符')
        at = datetime.fromisoformat(frame['at'])
        if kind:
            event = next(events, None)
            require(event and set(event) == {'action', 'requested_at', 'sent_at', 'ended_at', 'acknowledged'}
                    and event['action'] == kind and event['acknowledged'] is True, '动作次序或回执不符')
            requested, sent, ended = (datetime.fromisoformat(event[k])
                                      for k in ('requested_at', 'sent_at', 'ended_at'))
            require((previous is None or previous <= requested) and requested <= sent <= ended <= at,
                    '动作次序与相邻帧时间不符')
        previous = at
        return xml(current, front)

    def control(ns, rid, mode='tap'):
        raw = _get(folder, current['name'] + '.xml').decode()
        controls._resolve(raw, by_id(ns, rid), mode, token, lambda text: text == raw)

    def inventory(ns, expected):
        require(home(ns) == expected, '动作前后首页清单不符')
        if expected == created:
            _logo(_row(ns, name))

    def menu(ns, key):
        control(ns, H + 'btn_menu')
        menu_ns = sample('tap')
        require('任务管理' in _texts(by_id(menu_ns, H + 'll_task').iter()), '任务管理入口不明确')
        control(menu_ns, H + 'll_task')
        sample('tap', points[key])

    def leave(expected):
        ns = sample('back')
        if any(n.get('resource-id') == H + 'll_task' for n in ns):
            by_id(ns, H + 'll_task')
            ns = sample('back')
        inventory(ns, expected)
        return ns

    def add(ns):
        inventory(ns, original)
        control(ns, ADD)
        return sample('tap')

    def scan(index):
        for proof in scans[index]:
            sample('scroll' if proof['name'] in scrolls else None, proof)

    # L01–L03. Each perform starts with an independent read. The initial
    # activation is sent before the very first read of the session.
    ns = sample('activate', steps[0]['before'])
    require(points['baseline'] == steps[0]['before'], '选择页基线不符')
    menu(ns, 'initial_tasks')
    ns = leave(original)
    require(points['baseline_add'] == current, '选择页添加前证据不符')
    ns = add(ns)
    if 'baseline_loading' in points:
        require(points['baseline_loading'] == current, '选择页占位帧不符')
        ns = sample()
    require(points['baseline_picker'] == current, '选择页入口不符')
    picker(ns)
    scan(0)
    inventory(sample('back'), original)
    sample('activate', points['original'], PROBE)
    sample('activate', steps[0]['after'])
    picker(add(sample(proof=steps[1]['before'])))
    require(current == steps[1]['after'], '选择页步骤不符')
    picker(sample(proof=steps[2]['before']))
    scan(1)
    picker(add(sample('back')))
    scan(2)
    sample('select', points['selected'])

    # L04–L09. Visibility is a second read, and saving follows input readback.
    require(points['options'] == steps[3]['before'], '配置页步骤不符')
    sample(proof=points['options'])
    sample('create', points['created'])
    inventory(sample(proof=steps[4]['before']), created)
    sample(proof=steps[4]['after'])
    inventory(sample(proof=steps[5]['before']), created)
    opened = _probe(sample('open_clone', points['opened']))
    ns = sample(proof=steps[6]['before'])
    require(_probe(ns) == opened, '输入前分身不符')
    control(ns, PROBE + ':id/input', 'marker')
    ns = sample('marker')
    require(_probe(ns, entered=token) == opened, '输入回读不符')
    control(ns, PROBE + ':id/save')
    saved = _probe(sample('tap', points['saved']), 'SAVED', token)
    require(_probe(sample(proof=steps[7]['before']), 'SAVED', token) == saved, '返回前分身不符')
    sample('back', steps[7]['after'])
    inventory(sample(proof=steps[8]['before']), created)
    sample('activate', points['isolated'], PROBE)

    # L10–L11. The task manager may return via the menu or directly home.
    require(_probe(sample(proof=steps[9]['before'], front=PROBE))[1] == 'EMPTY', '原应用标记变化')
    ns = sample('activate')
    inventory(ns, created)
    menu(ns, 'running')
    sample('stop', points['stopped'])
    leave(created)
    reopened = _probe(sample('open_clone', points['reopened']))
    ns = sample(proof=steps[10]['before'])
    require(_probe(ns) == reopened, '清理前分身不符')
    control(ns, PROBE + ':id/input', 'marker')
    for kind, key in (('marker', 'clear_input'), ('clear_marker', 'cleared'), ('back', 'delete_row'),
                      ('long_press', 'delete_menu'), ('delete', 'delete_dialog')):
        sample(kind, points[key])
    menu(sample('confirm_delete', points['removed']), 'final_tasks')
    leave(original)
    sample('activate', points['final_original'], PROBE)
    sample('activate', points['final_home'])
    require(not list(events) and not list(frames), '动作次序含额外操作或帧')


def _baseline_entry(folder, points, scan, inventory, reference):
    def raw(proof):
        return _get(folder, proof['name'] + '.xml').decode()

    entry, scanned = raw(points['baseline_picker']), raw(scan[0])
    if 'baseline_loading' in points:
        loading = points['baseline_loading']
        require(reference and len(scan) == 1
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
        raw = _get(folder, proof['name']+'.xml').decode()
        _check_window(raw)  # nodes() discards third-party and unowned elements.
        ns = nodes(raw, picker_inventory=True)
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
    if 'return_recheck' in points:
        require(points['return_recheck'] == trace[7]['before'], '返回前复查未绑定当前证据')
    require(set(points) - {'baseline_loading', 'return_recheck'} == set(order) | {'baseline_add', 'baseline_picker'},
            '选择页或业务证据项不符')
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
    scrolls = set()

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
            scrolls.add(self.frames[0]['name'])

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
    records = (f for f in lookup.values() if f['session'] == alias)
    _timeline(folder, records, actions, trace, points, scans, scrolls, xml, original, name, token)
    entry = _baseline_entry(folder, points, scans[0], inventory, reference)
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
    installs = [s['fixture'].get('installation_sha256') for s in sessions]
    require(all(isinstance(s, str) and re.fullmatch('[0-9a-f]{64}', s) for s in installs)
            and len(set(installs)) == 2, '缺少独立安装身份')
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
