"""Offline cross-check. Does not contact the phone or rewrite a task."""
import base64
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET
from zipfile import ZipFile
from .common import canonical, read, require, sha, manifest
from .device import target_tree
from .engine import feature_rows, load_sealed, cases_from
from .report import stats, row_values, HEADER, navigation_result, render_html
from .screen import navigation_view


def _check_submission(folder, task):
    require(set(task['artifacts']) == {'features.xlsx', 'cases.json', 'report.html',
            'run.json', 'frozen.json', 'inputs.json'} and not folder.is_symlink() and
            all(not p.is_symlink() and (not p.is_file() or p.stat().st_nlink == 1)
                for p in folder.iterdir()), '任务文件不完整或存在链接')
    data = (folder / 'submission.json').read_bytes()
    receipt = json.loads(data)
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
        png = (folder/(key+'.png')).read_bytes()
        require(sha(xml) == frame['xml'] and sha(png) == frame['png'] and
                png.startswith(b'\x89PNG\r\n\x1a\n') and b'IEND' in png[-16:], '现场证据未匹配')
        view = navigation_view(xml.decode('utf-8'), task['package'], frame['front'])
        require(not view.barrier and view.page and view.state and
                all(getattr(view, field) == frame[field]
                    for field in ('page', 'state', 'title', 'barrier', 'notice')), 'XML 与状态不符')
        views[key] = view

    # A launch always refreshes the source. All other events continue the same trace.
    cursor = 0
    receipts = read(folder/'actions.json')
    require(len(receipts) == len(run['events']), '动作回执数量不符')
    for i, (event, receipt) in enumerate(zip(run['events'], receipts)):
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
        if event.get('session_start'):
            require(i in (0, run['actions']) and event['before'] is None and event['source'] is None
                    and event['kind'] == 'launch' and cursor < len(names)
                    and event.get('after') == names[cursor], '首次启动记录不符')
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
    cursor = 1  # The launch is already checked by the caller.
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
    taps = {e['before']: e for e in discovery if e['stage'] == '探索' and e['kind'] == 'tap'}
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
        require(len(replay) == 1 and discovery[0].get('session_start') is True
                and discovery[0]['after'] == run['frames'][0]['name'], '缺少独立的恢复首屏记录')
        event = replay.pop()
        start = discovery[0]['after']
        initial, final = views[start], views[event['after']]
        require(event['stage'] == '恢复首屏' and event['kind'] == event['label'] == 'launch'
                and not event.get('session_start') and event['before'] and not final.barrier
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
    require(task['manifest']==manifest(), '运行源码或策略摘要与当前副本不同')
    explore = task.get('profile') == 'explore'
    if explore or folder.name.startswith('ex-'):
        _check_submission(folder, task)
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


if __name__=='__main__':
    print(json.dumps(verify(Path(sys.argv[1])),ensure_ascii=False,indent=2))
