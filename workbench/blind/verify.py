"""Offline cross-check. Does not contact the phone or rewrite a task."""
import base64
from datetime import datetime
from io import BytesIO
import json
import math
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET
from zipfile import ZipFile
from .common import POLICY, canonical, read, require, sha, manifest
from .device import (CAPTURE_REASONS, valid_handoff_trace, FOCUS_SECONDS, LAUNCH_WAIT_MS, MAX_PNG_BYTES, OBSERVATION_RETRY_MS,
                     OBSERVATION_WAIT_MS, STABILITY_WAIT_MS, target_tree, valid_device_pairs, valid_diagnostic,
                     valid_foreground_check, valid_rolls, valid_screenshot)
from .engine import blank, feature_rows, load_sealed, cases_from
from .report import stats, row_values, HEADER, navigation_result, render_html, xlsx
from .screen import DRIFT_CATEGORIES, navigation_view, dismiss_update


def _check_submission(folder, task):
    require(set(task['artifacts']) == {'features.xlsx', 'cases.json', 'report.html',
            'run.json', 'frozen.json', 'inputs.json'} and not folder.is_symlink() and
            all(not p.is_symlink() and (not p.is_file() or p.stat().st_nlink == 1)
                for p in folder.iterdir()), '任务文件不完整或存在链接')
    data = (folder / 'submission.json').read_bytes()
    receipt = json.loads(data)
    require(('capture_mode' not in task and 'capture_mode' not in receipt) or
            task.get('capture_mode') == receipt.get('capture_mode') == 'paired-v1',
            '采集模式与排队回执不符')
    require(sha(data) == task['submission_sha256'] and receipt['status'] == 'queued' and
            all(task[k] == receipt[k] for k in ('key', 'id', 'package', 'origin', 'profile',
                'revision', 'commit', 'queued', 'build', 'operator_sha256', 'manifest', 'retest_of')),
            '探索任务与排队回执不一致')
    require(task['profile'] == 'explore' and re.fullmatch(r'ex-[0-9a-f]{16}', folder.name)
            and task['id'] == task['key'] == folder.name and task['origin'] == 'console'
            and task['retest_of'] is None and task['build'] == task['manifest']['build']
            and task['package'] == task['target']['package'] and task['revision'] == task['commit'],
            '探索任务与目标不符')
    require(task['worker_exit'] == 0 and read(folder/'session.private.json').get('closed') is True
            and not (folder/'stop').exists(), '探索进程或会话未正常结束')


def _retry_times(raw):
    rows = json.loads(raw)
    errors = {'TimeoutError', 'RemoteError', 'ConnectionError', 'ConnectionResetError',
              'BrokenPipeError', 'ConnectionAbortedError', 'ConnectionRefusedError', 'RemoteDisconnected'}
    require(isinstance(rows, list) and rows and all(row['error'] in errors for row in rows)
            and raw == canonical([dict(at=r['at'], error=r['error'], message='') for r in rows]),
            '只读重试回执异常')
    return [r['at'] for r in rows]


def _check_retries(folder, run):
    path = folder/'observation-retries.json'
    key = 'observation_retries_sha256'
    if not path.exists():
        require(key not in run, '缺少只读重试回执')
        return
    require(path.is_file() and path.stat().st_nlink == 1, '只读重试回执文件异常')
    raw = path.read_bytes()
    require(run.get(key) == sha(raw), '只读重试回执摘要不符')
    retries = _retry_times(raw)
    # A refresh before a relaunch also produces a frame. Assign retries to
    # individual capture intervals, excluding frames that already spent a resample.
    def millis(value):
        require(re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}\+00:00', value), '时间格式异常')
        return round(datetime.fromisoformat(value).timestamp()*1000)
    actions = {e['after']: (e, a) for e, a in zip(run['events'], read(folder/'actions.json'))}
    previous = 0
    cursor = 0
    for frame in run['frames']:
        end = millis(frame['at'])
        if cursor < len(retries) and millis(retries[cursor]) <= end:
            at = millis(retries[cursor])
            event, receipt = actions.get(frame['name'], ({}, {}))
            start = millis(receipt['ended_at']) if receipt else previous
            wait = LAUNCH_WAIT_MS if event.get('kind') == 'launch' else OBSERVATION_WAIT_MS
            require('resampled' not in event and at + 2 >= max(previous, start) + wait
                    and end + 2 >= at + OBSERVATION_RETRY_MS + OBSERVATION_WAIT_MS + STABILITY_WAIT_MS,
                    '只读重试与采样不符')
            cursor += 1
        previous = end
    require(cursor == len(retries), '存在多余只读重试')


def _has_checks(value):
    if isinstance(value, dict):
        return ('drift_checks' in value or 'launch_diagnostic' in value or 'rolling_pairs' in value or
                'device_pairs' in value or 'foreground_check' in value or 'handoff_trace' in value or
                any(_has_checks(v) for v in value.values()))
    if isinstance(value, list):
        return any(_has_checks(v) for v in value)
    return False


def _drift_checks(event, *, last_drift=False):
    if 'rolling_pairs' in event:
        require(event.get('resampled') is True and valid_rolls(event['rolling_pairs']),
                '补采中的相邻窗口记录异常')
    count = int(event.get('resampled') is True) + int(last_drift)
    if not count:
        require('drift_checks' not in event, '无关的首屏差异记录')
        return []
    checks = event.get('drift_checks')
    require(isinstance(checks, list) and len(checks) == count, '首屏差异记录数量不符')
    for row in checks:
        require(isinstance(row, list) and row and
                row == [key for key in DRIFT_CATEGORIES if key in row] and
                ('unknown' not in row or len(row) == 1), '首屏差异类别异常')
    return checks


def _device_windows(task, event, *, accepted=False, drift=False):
    """Charge only verified complete captures to this session's launch."""
    if task.get('capture_mode') != 'paired-v1' or event.get('session_start') is not True:
        require('device_pairs' not in event, '设备端采样归属异常')
        return 0
    rolls = event.get('rolling_pairs', [])
    count = int(event.get('resampled') is True) + len(rolls) + int(accepted or drift)
    if not count:
        require('device_pairs' not in event, '未发生配对却有时序')
        return 0
    rows = event.get('device_pairs')
    require(valid_device_pairs(rows) and len(rows) == count and rows[-1]['matched'] is accepted,
            '设备端采样数量或结果异常')
    durations = [row['host_ms'] for row in rows]
    require(durations[1:1+len(rolls)] == [r['ms'] for r in rolls], '补采耗时不符')
    if drift and event.get('resampled'):
        require(event.get('launch_diagnostic', {}).get('windows_ms') == [durations[0], durations[-1]],
                '首末配对耗时不符')
    return sum(durations)


def _check_frames(folder, task, run):
    names = ['frame-%04d' % n for n in range(1, len(run['frames'])+1)]
    require(names and [f['name'] for f in run['frames']] == names and
            {p.name for p in folder.iterdir() if p.suffix in ('.png', '.xml')} ==
            {k+ext for k in names for ext in ('.png', '.xml')}, '帧编号或数量异常')
    views = {}
    for frame in run['frames']:
        key = frame['name']
        xml = (folder/(key+'.xml')).read_bytes()
        require(frame['front'] == task['package'] and target_tree(xml, task['package']),
                '证据超出目标应用范围')
        path = folder/(key+'.png')
        require(path.stat().st_size <= MAX_PNG_BYTES, '现场截图过大')
        png = path.read_bytes()
        require(sha(xml) == frame['xml'] and sha(png) == frame['png'] and
                valid_screenshot(png), '现场证据未匹配')
        view = navigation_view(xml.decode('utf-8'), task['package'], frame['front'])
        require(not view.barrier and view.page and view.state and
                all(getattr(view, field) == frame[field]
                    for field in ('page', 'state', 'title', 'barrier', 'notice')), 'XML 与状态不符')
        views[key] = view

    # A launch always refreshes the source. All other events continue the same trace.
    cursor = 0
    receipts = read(folder/'actions.json')
    require((folder/'actions.json').read_bytes() == canonical(receipts)
            and not _has_checks(receipts), '原始动作回执格式或差异字段异常')
    require(len(receipts) == len(run['events']), '动作回执数量不符')
    for i, (event, receipt) in enumerate(zip(run['events'], receipts)):
        require('resampled' not in receipt and ('resampled' not in event or
                (event['resampled'] is True and event.get('session_start') is True
                 and event['kind'] == 'launch' and (event['stage'] == '探索' if i == 0
                 else re.fullmatch('C[0-9]{4}', event['stage'])))), '仅允许会话首次启动补采一次')
        _drift_checks(event)
        pair_ms = _device_windows(task, event, accepted=True)
        require(event['kind'] == receipt['action'] and not event.get('error') and
                receipt.get('acknowledged') is True and receipt.get('sent_at') and
                receipt.get('ended_at'), '缺少已确认的设备动作')
        require('continuation' not in receipt and ('continuation' not in event or
                (event['continuation'] is True and event['kind'] == 'scroll'
                 and i >= run['actions'] and re.fullmatch(r'C[0-9]{4}', event['stage']))),
                '补滚只能出现在独立复测的同一用例中')
        if event['kind'] == 'scroll':
            require(type(event.get('can_scroll_more')) is bool and
                    event['can_scroll_more'] is receipt.get('can_scroll_more'),
                    '滚动余量缺失、类型错误或与设备回执不符')
        else:
            require('can_scroll_more' not in event and 'can_scroll_more' not in receipt,
                    '非滚动动作含滚动余量')
        if 'preparation' in event:
            previous = run['events'][i-1] if i else {}
            require(task.get('capture_mode') == 'paired-v1' and event['kind'] == 'tap'
                    and event['preparation'] == 'dismiss_update' and 'session_start' not in event
                    and previous.get('kind') == 'launch' and previous['stage'] == event['stage']
                    and previous['after'] == event['before'] and i != run['actions'],
                    '提示关闭必须紧跟同阶段启动')
            allowed = dismiss_update(views[event['before']])
            require(allowed and (allowed['key'], allowed['label']) == (event['entry_key'], event['label']),
                    '关闭动作与原始升级提示不符')
        if event.get('session_start'):
            require(i in (0, run['actions']) and event['before'] is None and event['source'] is None
                    and event['kind'] == 'launch' and cursor < len(names)
                    and event.get('after') == names[cursor], '首次启动记录不符')
            if 'rolling_pairs' in event or 'device_pairs' in event:
                sessions = run['sessions']
                phase = int(i != 0)
                end = (sessions[phase+1] if phase+1 < len(sessions)
                       else read(folder/'session.private.json'))
                dates = [task['started'], sessions[phase]['at'], event['at'],
                         receipt['requested_at'], receipt['sent_at'], receipt['ended_at'],
                         run['frames'][cursor]['at'], end['at'], task['ended']]
                require(all(re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}\+00:00', s)
                            for s in dates) and dates == sorted(dates), '相邻采样超出会话范围')
                ms = [round(datetime.fromisoformat(s).timestamp()*1000) for s in dates]
                minimum = LAUNCH_WAIT_MS + STABILITY_WAIT_MS
                if event.get('resampled'):
                    minimum += OBSERVATION_WAIT_MS + STABILITY_WAIT_MS
                cost = pair_ms if 'device_pairs' in event else sum(r['ms'] for r in event['rolling_pairs'])
                require(ms[6]-ms[5]+2 >= minimum + cost,
                        '相邻采样耗时超出启动区间')
                if phase == 0:
                    elapsed = run['elapsed']
                    require(type(elapsed) is float and math.isfinite(elapsed)
                            and ms[6]-ms[2]-2 <= elapsed*1000 <= ms[7]-ms[1]+2,
                            '相邻采样与探索耗时不符')
            after = views[event['after']]
            require((event['target'], event['barrier']) == (after.state, after.barrier),
                    '首次启动与目标帧不符')
            cursor += 1
            continue
        if event['kind'] == 'launch':
            cursor += 1
        require(0 < cursor < len(names) and event['before'] == names[cursor-1] and
                event.get('after') == names[cursor], '动作前后帧缺失或顺序不符')
        before, after = views[event['before']], views[event['after']]
        require((event['source'], event['target'], event['barrier']) ==
                (before.state, after.state, after.barrier), '动作状态与原始帧不符')
        if event['kind'] == 'scroll':
            choices = [c for c in before.choices if c['kind'] == 'scroll'
                       and c['key'] == event.get('entry_key')]
            require(len(choices) == 1 and not choices[0]['reason'] and
                    choices[0]['container'] == event.get('container') and
                    choices[0]['label'] == event['label'], '滚动容器不唯一、不可用或有风险')
        cursor += 1
    require(cursor == len(names), '存在无动作证据')
    return views


def _check_scroll_paths(run, discovery, views):
    """Bind every occurrence of a scroll edge to its original DFS action."""
    original = {}
    for i, event in enumerate(discovery):
        if event['kind'] != 'scroll':
            continue
        key = (event['source'], event['entry_key'])
        if event['stage'] == '探索':
            require(key not in original, '探索中重复滚动同一来源和容器')
            original[key] = event
        else:
            require(event['stage'] == '重访' and key in original, '重访滚动缺少探索依据')
            prior = original[key]
            if (event['can_scroll_more'] is not prior['can_scroll_more'] or
                    event['target'] != prior['target']):
                require(i+1 == len(discovery) or discovery[i+1]['kind'] in ('back', 'launch'),
                        '重访滚动不符后仍沿原路径执行')
    linked = set()
    for row in run['entries']:
        path = row['path']
        for i, step in enumerate(path):
            entry = step['entry']
            require('continuation' not in step, '补滚不能改写冻结路径')
            if i+1 < len(path):
                require(step['target'] and path[i+1]['source'] == step['target'], '探索路径断开')
            if entry['kind'] != 'scroll' or step['target'] is None:
                require('can_scroll_more' not in step, '非滚动或未执行步骤含滚动余量')
                continue
            key = (step['source'], entry['key'])
            event = original.get(key)
            require(event and step.get('can_scroll_more') is event['can_scroll_more'] and
                    step['target'] == event['target'] and entry in views[event['before']].choices,
                    '冻结滚动步骤与探索动作不符')
            if i == len(path)-1:
                require(key not in linked and row['entry'] == entry and row['from'] == step['source']
                        and row.get('to') == step['target'] and
                        row['proof'] == [event['before'], event['after']], '滚动探索证据不符')
                linked.add(key)
    require(linked == set(original), '探索滚动缺少对应路径')


def _path_matches(path, events, views):
    """Align physical events to logical steps, permitting one bounded continuation."""
    cursor = 2 if len(events) > 1 and 'preparation' in events[1] else 1
    for step in path:
        entry = step['entry']
        view = views[events[cursor-1]['after']]
        if view.state != step['source'] or entry['reason'] or view.choices.count(entry) != 1:
            require(cursor == len(events), '来源或安全条件变化后仍执行动作')
            return False
        require(cursor < len(events), '缺少复测动作')
        event = events[cursor]
        cursor += 1
        require('continuation' not in event and event['source'] == step['source'] and
                event['kind'] == entry['kind'] and event['label'] == entry['label'],
                '复测动作与冻结步骤不符')
        if entry['kind'] == 'scroll':
            require(event['entry_key'] == entry['key'], '复测滚动容器变化')
            if cursor < len(events) and 'continuation' in events[cursor]:
                extra = events[cursor]
                middle = views[event['after']]
                require(step['can_scroll_more'] is False and event['can_scroll_more'] is True
                        and middle.choices.count(entry) == 1 and extra['entry_key'] == entry['key']
                        and extra['before'] == event['after'] and extra['stage'] == event['stage'],
                        '补滚条件或容器不符')
                event = extra
                cursor += 1
            if event['can_scroll_more'] is not step['can_scroll_more']:
                require(cursor == len(events), '滚动余量不符后仍执行动作')
                return False
        if event['target'] != step['target']:
            require(cursor == len(events), '目标状态不符后仍执行动作')
            return False
    require(cursor == len(events), '存在额外的复测动作')
    return True


def _check_replay(row, events, views):
    replay = row.get('replay')
    require(replay and events and events[0]['kind'] == 'launch' and
            replay['proof'] == [k for e in events for k in (e['before'], e['after']) if k is not None] and
            replay['expected'] == row['to'] and replay['actual'] == events[-1]['target'] and
            replay['observed'] == views[events[-1]['after']].title, '复测断言或证据未绑定')
    matches = _path_matches(row['path'], events, views) and replay['actual'] == replay['expected']
    require((matches and replay['status'] == 'passed' and not replay['reason']) or
            (not matches and replay['status'] == 'failed' and replay['reason']),
            '复测结果与实际路径不符')


def _check_navigation(folder, task, run, cases, rows):
    """Recompute assertions from the recorded navigation, never from a business oracle."""
    views = _check_frames(folder, task, run)
    require(cases['scope'] == 'navigation' and cases['business'] == 'unverified' and
            cases['frozen_sha256'] == run['plan_sha256'] and
            cases['results'] == {r['id']: navigation_result(r) for r in rows}, '复测结果未绑定')
    require([r['id'] for r in run['entries']] ==
            ['F%04d' % i for i in range(1, len(run['entries'])+1)], '功能编号不唯一或缺失')
    expected = set()
    for state, item in run['states'].items():
        view = views[item['frame']]
        require(view.state == state and view.page == item['page'], '来源状态未绑定')
        expected.update((state, e['key']) for e in view.choices if e['kind'] == 'tap')
    require(len(rows) == len(expected) and expected ==
            {(r['from'], r['entry']['key']) for r in rows}, '入口重复或遗漏')

    discovery, replay = run['events'][:run['actions']], run['events'][run['actions']:]
    require(discovery and discovery[0]['kind'] == 'launch' and len(discovery) == run['actions']
            and all(e['stage'] in ('探索', '重访', '返回') for e in discovery), '探索动作不符')
    _check_scroll_paths(run, discovery, views)
    taps = {e['before']: e for e in discovery if e['stage'] == '探索' and e['kind'] == 'tap'
            and 'preparation' not in e}
    for row in rows:
        proof, entry = row['proof'], row['entry']
        source = views[proof[0]]
        require(source.state == row['from'] and entry in source.choices and
                row['depth'] == len(row['path']) and row['path'][-1] ==
                dict(source=row['from'], target=row.get('to'), entry=entry), '入口与来源证据不符')
        if len(proof) == 2:
            event = taps.pop(proof[0], None)
            require(event and not entry['reason'] and event['after'] == proof[1] and
                    event['label'] == entry['label'] and event['target'] == row['to'] and
                    views[proof[1]].title == row['observed'], '入口与探索动作不符')
        else:
            require(len(proof) == 1 and row['status'] in ('skipped', 'blocked'), '探索证据不全')
        if row['status'] == 'observed':
            require(not event.get('error') and not event['barrier'] and row['to'] and
                    row['to'] != row['from'] and not row['reason'], '首次观察缺少有效状态变化')
            cid = 'C'+row['id'][1:]
            actions = [e for e in replay if e['stage'] == cid]
            require(actions == replay[:len(actions)], '复测顺序与冻结用例不符')
            _check_replay(row, actions, views)
            replay = replay[len(actions):]
        else:
            require('replay' not in row and row['reason'], '未覆盖原因缺失或违规复测')
    repeated = [r['replay'] for r in rows if 'replay' in r]
    if repeated:
        require((len(replay) == 1 or len(replay) == 2 and 'preparation' in replay[1])
                and discovery[0].get('session_start') is True
                and discovery[0]['after'] == run['frames'][0]['name'], '缺少独立的恢复首屏记录')
        launch = replay.pop(0)
        event = replay.pop() if replay else launch
        prepared = len(discovery) > 1 and 'preparation' in discovery[1]
        start = discovery[1 if prepared else 0]['after']
        initial, final = views[start], views[event['after']]
        require(launch['stage'] == '恢复首屏' and launch['kind'] == launch['label'] == 'launch'
                and not launch.get('session_start') and launch['before'] and not final.barrier
                and event.get('expected') == dict(name=start, page=initial.page, state=initial.state)
                and event.get('matched') is True and final.page == initial.page
                and final.state == initial.state, '恢复首屏证据或断言不符')
    require(not taps and not replay, '存在未登记入口或复测动作')
    phases = ['自主探索'] + (['独立复测'] if repeated else [])
    sessions = run['sessions']
    require([s['phase'] for s in sessions] == phases and
            len({s['alias'] for s in sessions}) == len(phases) and
            all(s['alias'] and s['cleanup'] == 'confirmed' for s in sessions),
            '会话不独立或清理未确认')
    summary = stats(run)
    if summary['failed']:
        result = ('failed', 1)
    elif summary['minimum_met']:
        result = ('completed', 0)
    else:
        result = ('insufficient', 2)
    require((task['status'], task['exit_code']) == result, '终态与导航复测结果不一致')
    summary['minimum_met'] = task['status'] == 'completed'
    require(task['summary'] == dict(summary, missing=[]) and run['end'] and
            not any(r['status'] == 'new' for r in run['entries']), '统计或结束原因不符')
    html, missing = render_html(folder, task, run, summary)
    require(not missing and sha(html) == task['artifacts']['report.html'], '报告与实际记录不符')
    return dict(**summary, frames=len(views), digest=run['plan_sha256'], artifacts=task['artifacts'])


def verify(folder):
    task=read(folder/'task.json')
    run=read(folder/'run.json')
    require('foreground_check' not in task and 'foreground_check' not in run,
            '前台诊断仅用于首次启动无帧受阻')
    require(task['manifest']==manifest(), '运行源码或策略摘要与当前副本不同')
    explore = task.get('profile') == 'explore'
    if explore or folder.name.startswith('ex-'):
        _check_submission(folder, task)
        # A later duplicate JSON key must not hide a private or misplaced value.
        require((folder/'run.json').read_bytes() == canonical(run)
                and (folder/'task.json').read_bytes() == canonical(task)
                and not _has_checks(task)
                and not _has_checks({k:v for k,v in run.items() if k != 'events'})
                and all(not _has_checks({k:v for k,v in e.items() if k not in ('drift_checks', 'rolling_pairs', 'device_pairs')})
                        for e in run['events']), '首屏差异归属或记录格式异常')
        for name in ('submission.json', 'session.private.json', 'inputs.json', 'frozen.json', 'cases.json'):
            raw = (folder/name).read_bytes()
            value = json.loads(raw)
            require(canonical(value) == raw and not _has_checks(value), '附属证据格式或首屏差异归属异常')
        require('capture_mode' not in task or not (folder/'observation-retries.json').exists(),
                '设备端采集不允许重发')
        _check_retries(folder, run)
        require(run['phase'] == task.get('phase', '完成') == '完成' and 'error' not in run
                and 'capture_code' not in run and {'capture_code', 'observation_retries_sha256'}.isdisjoint(task)
                and run['end'] not in CAPTURE_REASONS.values()
                and task.get('error') not in CAPTURE_REASONS.values()
                and (task['status'] != 'completed' or task.get('error', '') == ''),
                '封存轨迹与采集终态冲突')
    require(task['cleanup']=='confirmed' and (explore or task['exit_code']==0), '任务退出或清理异常')
    for name,digest in task['artifacts'].items():
        require(sha((folder/name).read_bytes())==digest,'文件摘要不符 '+name)
    inputs=read(folder/'inputs.json')
    require(not inputs['denied'] and not inputs['flow_files'] and not inputs['target_rules']
            and not any('at01' in m or m.startswith('flow') for m in inputs['modules']+inputs['opened']),
            '检查输入审计')
    plan=load_sealed(folder,run['plan_sha256'])
    cases=read(folder/'cases.json')
    rows=feature_rows(run)
    require(cases['cases']==plan['cases']==cases_from(rows) and
            cases['target']==task['target']==plan['target'], '派生用例与冻结预期不一致')
    with ZipFile(folder/'features.xlsx') as z:
        doc=ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
        sheet=[[c.text or '' for c in r.findall('.//{*}t')] for r in doc.findall('.//{*}row')]
        require(sheet==[HEADER]+[row_values(r,task['target'],explore) for r in rows],
                '功能需求表字段不一致')
    if explore:
        # JSON booleans must not compare equal to integer 0 or 1.
        require(canonical(cases['cases']) == canonical(plan['cases']) == canonical(cases_from(rows)),
                '冻结用例字段类型不一致')
        require('workbench.blind.engine' in inputs['modules'] and
                not any(m.startswith('workbench.clone') for m in inputs['modules']), '导入了专项流程')
        return _check_navigation(folder, task, run, cases, rows)
    html=(folder/'report.html').read_bytes()
    keys=set()
    for f in run['frames']:
        keys.add(f['name'])
        for ext in ('xml','png'):
            raw=(folder/(f['name']+'.'+ext)).read_bytes()
            require(sha(raw)==f[ext] and base64.b64encode(raw) in html,'现场证据未匹配')
    for e in run['events']:
        require(e.get('before') in keys and e.get('after') in keys, '前后证据不全')
    for c,r in zip(plan['cases'],rows):
        require(c['feature'].encode() in html and c['feature'] in cases['results'],'产物 ID 不一致')
        if c['runnable']:
            test=r['replay']
            require(test['expected']==c['target'] and test==cases['results'][r['id']], '断言未绑定')
            if test['status']=='passed':
                actions=[e for e in run['events'] if e['stage']==c['id']]
                require(len(actions)==1+len(c['path']) and actions[0]['kind']=='launch'
                        and test['actual']==test['expected'] and all(not e.get('error') and
                        not e.get('barrier') for e in actions) and all(
                         (e['source'],e['target'],e['kind'])==(s['source'],s['target'],s['entry']['kind'])
                         for e,s in zip(actions[1:],c['path'])), '复测步骤与断言不匹配')
        else:
            require('replay' not in r and r['reason'], '未覆盖原因缺失或违规复测')
    summary=stats(run)
    require(all(task['summary'][k]==v for k,v in summary.items()),'统计不一致')
    require(run['end'] and not any(r['status']=='new' for r in run['entries']), '存在未说明的剩余入口')
    return dict(**summary, frames=len(keys), digest=run['plan_sha256'], artifacts=task['artifacts'])


def _blocked_trace(folder, task):
    run = read(folder/'run.json')
    require(run['capture_code'] not in ('pre_action', 'assistants'), '阻断阶段与已确认启动不符')
    reason = CAPTURE_REASONS[run['capture_code']]
    event, = run['events']
    session, = run['sessions']
    if run['capture_code'] == 'launch_status':
        require(task.get('capture_mode') == 'paired-v1' and not set(event).intersection(
            ('resampled', 'device_pairs', 'rolling_pairs', 'drift_checks', 'launch_diagnostic'))
            and 'foreground_check' not in run, '启动失败不应出现采集或交接')
    action, = read(folder/'actions.json')
    closed = read(folder/'session.private.json')
    launch = dict(stage='探索', kind='launch', label='launch', session_start=True,
                  before=None, source=None, at=event['at'])
    if 'resampled' in event:
        launch['resampled'] = True
    checks = _drift_checks(event, last_drift=run['capture_code'] == 'drift')
    if checks:
        launch['drift_checks'] = checks
    diagnostic_ms = 0
    if 'rolling_pairs' in event:
        require(run['capture_code'] != 'barrier', '补采窗口后不应再有首次预读阻断')
        launch['rolling_pairs'] = event['rolling_pairs']
        diagnostic_ms += sum(r['ms'] for r in event['rolling_pairs'])
        require(run['capture_code'] != 'drift' or 'launch_diagnostic' in event, '缺少首末窗口耗时')
    if 'launch_diagnostic' in event:
        data = event['launch_diagnostic']
        require(valid_diagnostic(data, checks), '首屏统计不符')
        launch['launch_diagnostic'] = data
        reads = data.get('inventory', {}).get('reads', 1)
        diagnostic_ms += sum(data['windows_ms']) + (reads - 1) * STABILITY_WAIT_MS
    pair_ms = _device_windows(task, event, drift=run['capture_code'] == 'drift')
    if 'device_pairs' in event:
        launch['device_pairs'] = event['device_pairs']
        # Host calls already include acquisition, encoding and transfer.
        diagnostic_ms = pair_ms + ((reads - 1) * STABILITY_WAIT_MS if 'launch_diagnostic' in event else 0)
    first = dict(phase='自主探索', cleanup='confirmed', at=session['at'], alias=session['alias'])
    elapsed = run['elapsed']
    expected = dict(blank(), events=[launch], sessions=[first], actions=1, phase='受阻',
                    elapsed=elapsed, end=reason, error=reason, capture_code=run['capture_code'])
    if 'foreground_check' in run:
        check = run['foreground_check']
        require(task.get('capture_mode') == 'paired-v1' and run['capture_code'] == 'foreground'
                and valid_foreground_check(check), '前台检查记录无效')
        # The canonical comparison below binds this to exactly one launch,
        # one session and no frames. Older records have no stage to infer.
        if check['stage'] == 'precheck':
            require('resampled' in event and 'rolling_pairs' not in event, '补采前台检查阶段异常')
        if check['stage'] in ('handoff', 'before_pair'):
            require(not checks and 'device_pairs' not in event and 'resampled' not in event,
                    '启动交接不应含采集或补采')
        expected['foreground_check'] = check
        if check['stage'] == 'handoff':
            require(valid_handoff_trace(run.get('handoff_trace'), check), '交接轨迹不完整或时序异常')
            expected['handoff_trace'] = run['handoff_trace']
    retry_at = []
    retries = folder/'observation-retries.json'
    if retries.exists():
        raw = retries.read_bytes()
        retry_at = _retry_times(raw)
        require(len(retry_at) == 1 and 'resampled' not in event, '只读重试回执异常')
        expected['observation_retries_sha256'] = sha(raw)
    require(type(elapsed) is float and math.isfinite(elapsed) and elapsed >= 0
            and re.fullmatch('[0-9a-f]{18}', first['alias'])
            and (folder/'run.json').read_bytes() == canonical(expected), '非单次无帧受阻')
    receipt = dict(action='launch', requested_at=action['requested_at'], sent_at=action['sent_at'],
                   acknowledged=True, ended_at=action['ended_at'])
    require((folder/'actions.json').read_bytes() == canonical([receipt]) and
            (folder/'session.private.json').read_bytes() == canonical(dict(closed=True, at=closed['at'])),
            '启动或关闭回执不完整')

    audit = read(folder/'inputs.json')
    modules, opened = audit['modules'], audit['opened']
    scoped = ['workbench', 'workbench.blind', 'workbench.blind.common', 'workbench.blind.device',
              'workbench.blind.engine', 'workbench.blind.screen', 'workbench.explore']
    required = {Path(name).name for name in task['manifest']['runtime'] if name.endswith(('.py', '.json'))}
    required.update({'task.json', 'run.json', 'session.private.json'})
    if retry_at:
        required.add(retries.name)
    require(modules == scoped and isinstance(opened, list) and len(opened) == len(set(opened))
            and required <= set(opened) and all(Path(m).name == m and 'at01' not in m.lower()
            and not m.lower().startswith('flow') and (m in required or m.endswith(('.py', '.pyc')))
            for m in opened)
            and (folder/'inputs.json').read_bytes() == canonical(dict(modules=modules, opened=opened,
                sample_ns=audit['sample_ns'], flow_files=[], target_rules=[], denied=[])), '输入审计异常')
    def stamp(ns):
        require(type(ns) is int and ns > 0, '无效时间')
        return ns // 1_000_000
    dates = [task['started'], session['at'], event['at'], action['requested_at'],
             action['sent_at'], action['ended_at'], *retry_at, closed['at'], task['ended']]
    require(all(re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}\+00:00', s)
                for s in dates), '时间格式异常')
    ms = [round(datetime.fromisoformat(s).timestamp()*1000) for s in dates]
    times = [stamp(task['queued']), *ms[:-1], stamp(audit['sample_ns']), ms[-1]]
    require(times == sorted(times), '回执顺序异常')
    # Discovery encloses the launch and any retry, inside the session. Both clocks
    # have millisecond precision, one rounded and the other truncated.
    # Only post-screenshot failures necessarily completed a stability interval.
    earliest_end = ms[5] + LAUNCH_WAIT_MS  # acknowledged launch ended
    if retry_at:
        require(ms[6] + 2 >= earliest_end, '只读重试早于首次采集')
        earliest_end = max(ms[6], earliest_end) + OBSERVATION_RETRY_MS + OBSERVATION_WAIT_MS
    elif 'resampled' in event:
        earliest_end += STABILITY_WAIT_MS + OBSERVATION_WAIT_MS + diagnostic_ms
    elif run['capture_code'] == 'drift':
        earliest_end += pair_ms
        require(elapsed >= POLICY['max_exploration_seconds'], '首次漂移缺少补采记录')
    # The ordinal is local to the final observation. A prior rejected pair
    # has its own wait above. Rolling windows share the final probe sequence.
    if 'foreground_check' in run:
        gaps = run['foreground_check']['index'] - 1
        if check['stage'] == 'handoff':
            earliest_end += run['handoff_trace']['samples'][-1]['ms']
        else:
            if check.get('focus') == 'deadline':
                earliest_end += FOCUS_SECONDS * 1000
            passed_gap = check['stage'] in ('before_pair', 'paired_return', 'after_pair')
            earliest_end += max(gaps, int(passed_gap or 'rolling_pairs' in event)) * STABILITY_WAIT_MS
    elif 'rolling_pairs' in event or run['capture_code'] in ('post_barrier', 'drift'):
        earliest_end += STABILITY_WAIT_MS
    require(elapsed == round(elapsed, 3) and earliest_end <= ms[-2] + 2 and
            (earliest_end - ms[2] - 2)/1000 <= elapsed <= (ms[-2] - ms[1] + 2)/1000, '探索耗时异常')
    return run


def _blocked_launch(folder, task):
    # The isolated worker never imports the console. Rebuild its receipt only offline.
    from ..clone.exploration import prepare
    artifacts = {'run.json', 'inputs.json', 'cases.json', 'features.xlsx', 'report.html'}
    files = {'task.json', 'submission.json', 'session.private.json', 'worker.log', 'actions.json'}
    if (folder/'observation-retries.json').exists():
        files.add('observation-retries.json')
    require({p.name for p in folder.iterdir()} == files | artifacts and
            all(not p.is_symlink() and p.is_file() and p.stat().st_nlink == 1 for p in folder.iterdir())
            and (folder/'worker.log').stat().st_size == 0, '受阻记录目录异常')
    package, target = task['package'], task['target']
    queued = dict(key=folder.name, status='queued', exit_code=2, queued=task['queued'],
                  **prepare(folder.name, 'console', package))
    if 'capture_mode' in task:
        require(task['capture_mode'] == 'paired-v1' and not (folder/'observation-retries.json').exists(),
                '采集模式或重试异常')
        queued['capture_mode'] = task['capture_mode']
    raw = canonical(queued)
    require((folder/'submission.json').read_bytes() == raw and re.fullmatch('[0-9a-f]{64}', task['device_key'])
            and set(target) == {'package','model','sdk','app_version','version_code','activity'}
            and target['package'] == package and all(isinstance(s, str) and s.strip() for s in target.values())
            and target['sdk'].isdigit() and target['version_code'].isdigit()
            and re.fullmatch(re.escape(package)+r'/[A-Za-z0-9_.$]+', target['activity']), '入队或目标异常')
    run = _blocked_trace(folder, task)
    metrics = stats(run)
    expected = dict(queued, submission_sha256=sha(raw), status='blocked', phase='受阻',
                    started=task['started'], ended=task['ended'], restored=True, worker_exit=2,
                    cleanup='confirmed', error=run['error'], target=target, device_key=task['device_key'],
                    summary=dict(metrics, missing=[]),
                    artifacts={k:sha((folder/k).read_bytes()) for k in artifacts})
    require((folder/'task.json').read_bytes() == canonical(expected), '任务或摘要不符')
    cases = dict(target=target, cases=[], results={}, frozen_sha256=None,
                 scope='navigation', business='unverified')
    html, missing = render_html(folder, task, run, metrics)
    require(not missing and (folder/'report.html').read_bytes() == html and
            (folder/'cases.json').read_bytes() == canonical(cases), '空报告或用例不符')
    # ZIP timestamps vary. Compare every member, including relationships.
    with ZipFile(folder/'features.xlsx') as given, ZipFile(BytesIO(xlsx([]))) as empty:
        require(given.namelist() == empty.namelist() and all(
                given.getinfo(k).file_size == empty.getinfo(k).file_size and given.read(k) == empty.read(k)
                for k in empty.namelist()), '空表不符')
    return dict(status='blocked', minimum_met=False, business='unverified',
                frames=0, reason_code=run['capture_code'])


def main(args):
    try:
        path, = args
        folder = Path(path)
        require(not folder.is_symlink() and not (folder/'task.json').is_symlink()
                and (folder/'task.json').is_file(), '无效任务')
        task = read(folder/'task.json')
        blocked = task.get('status') == 'blocked' and task.get('profile') == 'explore'
        result = _blocked_launch(folder, task) if blocked else verify(folder)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2 if blocked else 0
    except Exception:
        print('证据不完整或不一致', file=sys.stderr)
        return 1


if __name__=='__main__':
    sys.exit(main(sys.argv[1:]))
