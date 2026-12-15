"""Public per-feature review. Never import it as session evidence."""
from hashlib import sha256
import json

from ..blind.common import require
from ..clone import report
from . import preflight


DESTINATION = {
    'F0002': '搜索页', 'F0003': '用户中心', 'F0005': '选择应用页',
    'F0008': '用户中心', 'F0009': '选择应用页', 'F0010': '首页',
    'F0017': '任务管理页', 'F0028': '常见问题页', 'F0033': '关于页',
}


def attempt_matrix(snapshot):
    """Validate the redacted frame references without asserting custody of the raw files."""
    attempts = snapshot['attempts']
    # Keep the original complete, clipped and reversed-scroll attempts immutable.
    raw = json.dumps(attempts[:3], sort_keys=True, separators=(',', ':')).encode()
    require(len(attempts) >= 3 and sha256(raw).hexdigest() == snapshot['history_digest'],
            '前次会话记录被更改或删除')
    require(len({r['label'].strip() for r in attempts}) == len(attempts),
            '首轮、原复测和补测不得混用')
    for row in attempts:
        frames = row['frames']
        require(row['label'].strip() and row['note'].strip() and type(row['pairs']) is int
                and row['pairs'] > 0 and type(row['exit']) is int and row['exit'] in (0, 1, 2)
                and len(frames) <= len(report.CHAIN) and (row['exit'] != 0 or len(frames) == len(report.CHAIN)),
                '试验退出码、配对总数或步骤数量异常')
        for pair in frames:
            require(len(pair) == 2 and all(type(n) is int for n in pair)
                    and 1 <= pair[0] < pair[1] <= row['pairs'], '步骤前后帧越界或逆序')
        require(len({tuple(pair) for pair in frames}) == len(frames),
                '两个步骤不能引用完全相同的帧对')
        for i in range(1, len(frames)):
            # L04 and L05 can use the same creation result. L05 and L09 compare
            # against an earlier inventory and original-app baseline respectively.
            prev, (before, after) = frames[i-1][1], frames[i]
            require(after > prev or (i == 4 and after == prev), '结果帧逆序或复用')
            if i not in (4, 8):
                require(before >= prev, '缺少上一步之后的操作前帧')
            elif i == 4:
                require(before <= frames[3][0], '缺少创建前清单')
            else:
                require(before < frames[6][0], '缺少写入前原应用基线')
    require(snapshot.get('compared') == [attempts[0]['label'], attempts[-1]['label']],
            '复测对照未绑定首轮与本次尝试')
    require(len(attempts[0]['frames']) == 11 and attempts[0]['exit'] == 0
            and len(attempts[1]['frames']) == 2 and attempts[1]['exit'] == 2,
            '保留完整首轮和受阻复测')
    check = snapshot['pair_check']
    require(set(check) == {'same_device', 'same_build', 'same_plan', 'different_sessions', 'different_written_values',
                            'both_restored', 'both_digests_verified'}
            and all(type(v) is bool for v in check.values()), '两轮来源核对不完整')
    verified = [fid for fid in sorted(report.CHAIN) if snapshot['steps'][fid][0] == 'verified']
    require(verified == sorted(report.CHAIN)[:len(verified)], '未通过的前序步骤不能被跳过')
    if attempts[-1]['exit'] == 0:
        require(len(verified) == 11, '成功的完整复测必须覆盖所有步骤')
    for fid in sorted(report.CHAIN):
        index = int(fid[1:]) - 1
        if snapshot['steps'][fid][0] == 'verified':
            require(check['same_device'] and check['same_build'] and check['same_plan']
                    and check['different_sessions'] and check['both_restored']
                    and check['both_digests_verified'] and index < len(attempts[-1]['frames']),
                    '缺少独立复测或还原凭据')
            if index >= 6:
                require(check['different_written_values'] and attempts[-1]['exit'] == 0,
                        '不能复用写入值或拼接中断会话')
    return attempts


def build(entries):
    contract = report.CONTRACT
    snapshot = contract['portable_review']
    chain = snapshot['steps']
    require(set(chain) == report.CHAIN, '缺少链路复核步骤')
    incident = contract['sample']['recreation']
    require(snapshot['incident_status'] == 'failed' and type(snapshot['incident_check_exit']) is int
            and snapshot['incident_check_exit'] == 1 and type(incident['recheck_exit']) is int
            and incident['recheck_exit'] == 1 and incident['original_empty'] is True
            and incident['distinct_process'] is True and incident['initial_value_matches_previous'] is True
            and type(incident['write_count']) is int and incident['write_count'] == 0,
            '缺少旧标记重现的独立结论')
    attempts = attempt_matrix(snapshot)
    by_id = {row['id']: row for row in entries}
    cases = []
    for template in preflight.blocked_cases(entries):
        fid = template['id']
        item = {key: template[key] for key in ('id','label','steps','precondition','expected')}
        if fid in chain:
            status, actual = chain[fid]
            index = int(fid[1:]) - 1
            refs = []
            for attempt in attempts:
                frames = attempt['frames']
                if index < len(frames):
                    before, after = frames[index]
                    ref = f'{before:02} → {after:02}'
                else:
                    ref = '受阻' if index == len(frames) else '未执行'
                refs.append(attempt['label'] + ' ' + ref)
            evidence = ' · '.join(refs)
            module = '分身复测'
            if fid == 'L03':
                evidence += '。首次补测另有受阻帧 12 → 14 → 16。'
            if fid == 'L11':
                item['steps'][-1] = ('核准本轮分身和保存回执。仅在本轮分身精确清除本轮测试标记，'
                                     '核实为空后删除本轮分身，检查基线、任务、临时输入和安装状态。')
            if fid == 'L07':
                evidence += '。另有早期重建初值断言失败，四对原件复核退出 1。该次 28 对退出 2，清退 14 对退出 0。'
            if len(item['steps']) >= 7:
                item['steps'][6] = '核对分身初始值为空后，写入本轮专属标记并回读。非空即停止写入。'
            paired = '跨任务独立复现' if len(attempts) > 2 else '同任务独立复现'
            scope = paired if status == 'verified' else '受阻，缺少完整复测证据'
        else:
            row = by_id[fid]
            module = '导航 · ' + row['source']
            if fid in contract['gap_review']:
                status, actual = contract['gap_review'][fid]
                evidence = {'F0005': '添加与返回补测 · 01–02',
                            'F0009': '独立导航双轮 · 搜索页添加',
                            'F0010': '添加与返回补测 · 04–07',
                            'F0007': '独立导航双轮 · 重复搜索',
                            'F0011': '添加与返回补测 · 04'}.get(fid, '历史入口定位 · ' + row['first'][0])
                scope = '原缺口 · 导航复现' if status == 'verified' else '原缺口 · 受阻'
                if status == 'blocked' and fid not in ('F0007', 'F0011'):
                    item['steps'][-2] = '仅定位控件，不触发操作 · ' + item['steps'][-2]
            else:
                status, actual = 'verified', '历史导航已复现。仅验证到达目标页。'
                evidence = '历史导航 · ' + ' → '.join(row['frames'])
                scope = '历史双轮'
            if status == 'verified':
                item['steps'][-1] = item['expected'] = '进入' + DESTINATION[fid] + '，仅核对目标页面。'
        require(status in report.STATUS and actual.strip() and evidence.strip(), '复核说明不完整')
        item.update(module=module, status=status, actual=actual, evidence=evidence, scope=scope)
        cases.append(item)
    require(len(cases) == len({row['id'] for row in cases}) == 43, '复核编号有误')
    return dict(attempts=attempts, pair_check=snapshot['pair_check'], compared=snapshot['compared'],
                adapter_note=snapshot['adapter_note'], version=snapshot['version'], title=snapshot['title'], incident=snapshot['incident'],
                incident_status=snapshot['incident_status'], incident_evidence=snapshot['incident_evidence'],
                incident_check_exit=snapshot['incident_check_exit'],
                purpose='跨任务逐项复核。原件保留在测试 Mac。不能作为单次执行结果导入。',
                target=contract['target']['package'], cases=cases)


def sheet(summary):
    table = []
    for c in summary['cases']:
        table.append([c['id'], c['module'], c['label'], c['steps'][-1] if c['id'].startswith('L')
                      else c['steps'][-2], c['precondition'],
                      '\n'.join(f'{i}. {step}' for i, step in enumerate(c['steps'], 1)),
                      c['expected'] + '\n实测记录  ' + c['actual'], c['evidence'],
                      report.STATUS[c['status']], c['scope'],
                      '' if c['status'] == 'verified' else c['actual']])
    return report.spreadsheet(table)
