"""Public per-feature review. Never import it as session evidence."""
from ..blind.common import require
from ..clone import report
from . import preflight


DESTINATION = {
    'F0002': '搜索页', 'F0003': '用户中心', 'F0005': '选择应用页',
    'F0008': '用户中心', 'F0009': '选择应用页', 'F0010': '首页',
    'F0017': '任务管理页', 'F0028': '常见问题页', 'F0033': '关于页',
}


def build(entries):
    contract = report.CONTRACT
    snapshot = contract['portable_review']
    chain = snapshot['steps']
    require(set(chain) == report.CHAIN, '缺少链路复核步骤')
    require(snapshot['incident_status'] == 'failed' and snapshot['incident_check_exit'] == 1
            and contract['sample']['recreation']['recheck_exit'] == 1,
            '缺少旧标记重现的独立结论')
    by_id = {row['id']: row for row in entries}
    cases = []
    for template in preflight.blocked_cases(entries):
        fid = template['id']
        item = {key: template[key] for key in ('id','label','steps','precondition','expected')}
        if fid in chain:
            status, actual, evidence = chain[fid]
            module = '分身复测'
            if fid == 'L11':
                item['steps'][-1] = ('核准本轮分身和保存回执。仅在本轮分身精确清除本轮测试标记，'
                                     '核实为空后删除本轮分身，检查基线、任务、临时输入和安装状态。')
            if fid == 'L07':
                evidence += '。另有重建初值断言失败，四对原件复核退出 1。首轮 28 对退出 2，清退 14 对退出 0。'
            if len(item['steps']) >= 7:
                item['steps'][6] = '核对分身初始值为空后，写入本轮专属标记并回读。非空即停止写入。'
            scope = '独立双轮通过' if status == 'verified' else '独立双轮未通过'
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
    return dict(version=snapshot['version'], title=snapshot['title'], incident=snapshot['incident'],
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
