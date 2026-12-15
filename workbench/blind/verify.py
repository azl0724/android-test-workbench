"""Offline cross-check. Does not contact the phone or rewrite a task."""
import base64
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
from zipfile import ZipFile
from .common import read, require, sha, manifest
from .engine import feature_rows, load_sealed, cases_from
from .report import stats, row_values, HEADER


def verify(folder):
    task=read(folder/'task.json')
    run=read(folder/'run.json')
    require(task['manifest']==manifest(), '运行源码或策略摘要与当前副本不同')
    require(task['cleanup']=='confirmed' and task['exit_code']==0, '任务退出或清理异常')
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
        require(sheet==[HEADER]+[row_values(r,task['target']) for r in rows], '功能需求表字段不一致')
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
