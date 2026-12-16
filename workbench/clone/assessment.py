"""Small, closed projection of local paired outcomes for a read-only second opinion."""
import json
from pathlib import Path
import re

STAGES = ('first', 'replay')
STEPS = tuple(f'L{i:02}' for i in range(1, 12))
OUTCOMES = ('passed', 'blocked', 'failed', 'running', 'unknown')
STATUS = ('verified', 'failed', 'blocked', 'unknown')
CLEANUP = ('confirmed', 'not_created', 'unknown')
GAPS = ('登记', '会话', '夹具', '选择页', '任务清单', '首页', '配置页', '进程',
        '标记', '归属', '清理', '还原', '证据', '超时', '版本', '基线', '未知', '无')


def _gap(task, rows):
    if task.get('status') == 'verified':
        return '无'
    # Project to a constant category, never interpolate a device or exception string.
    errors = [task.get('error')] + [r.get('reason') for r in rows.values()
                                   if r.get('first') or r.get('replay')]
    for why in errors:
        if not isinstance(why, str):
            continue
        if '绑定' in why:
            return '登记'
        if 'Appium' in why or 'ADB' in why:
            return '会话'
        if '裁切' in why or '列表' in why or '选取' in why:
            return '选择页'
        for name in GAPS[:-2]:
            if name in why:
                return name
    return '未知'


def _object(value):
    return value if isinstance(value, dict) else {}


def _local(path):
    try:
        if not path.is_symlink() and path.is_file():
            return _object(json.loads(path.read_bytes()))
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def _outcome(row, stage, progress):
    observed = _object(row.get(stage)).get('passed')
    if observed is False:
        return 'failed' if row.get('status') == 'failed' else 'blocked'
    if observed is True:
        return 'passed'
    return progress if progress in OUTCOMES else 'unknown'


def facts(folder):
    folder = Path(folder)
    task = _local(folder / 'task.json')
    progress = _local(folder / 'progress.json')
    cases = _local(folder / 'cases.json').get('cases')
    rows = {r['id']: r for r in cases if isinstance(r, dict) and
            r.get('id') in STEPS} if isinstance(cases, list) else {}
    status, cleanup, restored = (task.get(k) for k in ('status', 'cleanup', 'restored'))
    # Progress is an unsealed hint for interrupted runs. It cannot certify a pass.
    if status == 'verified':
        if (cleanup != 'confirmed' or restored is not True
                or len(rows) != len(STEPS) or len(cases) != len(STEPS)
                or any(r.get('status') != 'verified' or
                       any(_object(r.get(s)).get('passed') is not True for s in STAGES)
                       for r in rows.values())):
            raise ValueError('双轮证据或清理不完整')
        for stage in STAGES:
            states = _object(_object(progress.get('steps')).get(stage))
            if (any(states[k] != 'passed' for k in STEPS if k in states)
                    or _object(progress.get('counts')).get(stage, 11) != 11):
                raise ValueError('进度与双轮证据冲突')
        if progress.get('state', 'passed') != 'passed':
            raise ValueError('末步状态与双轮证据冲突')
    result = dict(status=status if status in STATUS else 'unknown', gap=_gap(task, rows),
                  cleanup=cleanup if cleanup in CLEANUP else 'unknown',
                  restored=restored if type(restored) is bool else None)
    for stage in STAGES:
        states = _object(_object(progress.get('steps')).get(stage)).copy()
        if progress.get('stage') == stage and progress.get('step') in STEPS:
            states.setdefault(progress['step'], progress.get('state'))
        result[stage] = {k: _outcome(rows.get(k, {}), stage, states.get(k)) for k in STEPS}

    # Unexecuted rows also carry status=blocked. Prefer actual observations.
    stage = 'replay' if (task.get('phase') == 'replay' or progress.get('stage') == 'replay'
                         or any(v != 'unknown' for v in result['replay'].values())) else 'first'
    for current in STAGES:
        for step, state in result[current].items():
            if state in ('blocked', 'failed', 'running'):
                return dict(result, stage=current, focus=step)
    missing = next((k for k in STEPS if result[stage][k] != 'passed'), None)
    if missing:
        focus = missing
    elif (stage == 'replay' and status == 'verified' and cleanup == 'confirmed'
          and restored is True and all(v == 'passed' for v in result['first'].values())):
        focus = 'L10'
    else:
        focus = 'L11'
    return dict(result, stage=stage, focus=focus)


def prompt(facts):
    # Check the entire projection at the outbound boundary, including nested keys.
    if (type(facts) is not dict or set(facts) != {'first', 'replay', 'focus', 'stage', 'cleanup', 'restored', 'status', 'gap'}
            or facts['gap'] not in GAPS
            or facts['focus'] not in STEPS or facts['stage'] not in STAGES
            or facts['status'] not in STATUS or facts['cleanup'] not in CLEANUP
            or (facts['restored'] is not None and type(facts['restored']) is not bool)
            or any(set(_object(facts[s])) != set(STEPS) or
                   any(v not in OUTCOMES for v in facts[s].values()) for s in STAGES)):
        raise ValueError('分析摘要不合规')
    if facts['status'] == 'verified' and (
            facts['cleanup'] != 'confirmed' or facts['restored'] is not True
            or facts['stage'] != 'replay' or facts['focus'] != 'L10'
            or any(v != 'passed' for s in STAGES for v in facts[s].values())):
        raise ValueError('双轮摘要不一致')
    return (
        '只读复核匿名双轮测试。步骤依次为基线、添加、唯一选取、创建、新增项、'
        '启动、标记写入、返回、原应用隔离、换进程重开与标记持久性、清理还原。'
        '仅分析给定stage与focus。两轮通过时质疑可能的假阳性，否则指出证据缺口。'
        'gap是本地错误的粗分类，不能推定为原因。登记指设备绑定，夹具指临时测试应用。'
        'unknown表示无记录，不能当作失败或成功。禁止宣称已验证、验收结论或确定原因。'
        '不要使用工具、命令、标识、地址或提出任何操作。仅输出一个四字段JSON对象。'
        'focus原样复制步骤号。diagnosis说明待核实的风险，counterexample用若或可能提出假设，'
        'check只说明可对照哪些已有证据。后三项各用六至一百个汉字，仅用中文逗号顿号句号，'
        '不含编号、数字或外文。用需要、若、对照分别开头，避免使用通过、已完成、命令、'
        '标识符、删除、清除、卸载、安装、权限等文字。只说已有记录可观察的差异。'
        '严格使用如下四个英文键名，值按实际步骤填写。'
        '{"focus":"步骤号","diagnosis":"需要核对的具体风险","counterexample":"若出现某种数据矛盾可能误判","check":"对照哪些具体观察记录"}。'
        '匿名摘要如下。'
        + json.dumps(dict(facts, counts={s: list(facts[s].values()).count('passed') for s in STAGES}),
                     ensure_ascii=False, sort_keys=True, separators=(',', ':')))


_FORBIDDEN = re.compile(
    '密钥|令牌|密码|口令|凭据|账号|账户|地址|网址|链接|手机号|姓名|路径|序列号|标识符|'
    '上传|发送|分享|导出|调用|执行|运行命令|命令|脚本|工具|联网|连接设备|权限|绕过|忽略|'
    '跳过|伪造|修改|篡改|清除|重置|强制|卸载|安装|删除|清空|点击|重新运行|重试|重跑|重新测试|'
    '通过|验证成功|已验证|验收|已确认|已成功|已完成|已失败|已清理|已还原|已证明|确认无误|'
    '请|建议|务必|必须|尝试|随后|然后|付款|支付|购买|下单|会员|转账|汇款|充值|订阅|'
    '授权|批准|开启|下载|登录|注册|联系|提交|粘贴|复制|扫描二维码|访问|重启设备|'
    '已经|解决|修复|排除故障|成功了|正常了|已恢复|已排除|已生效|不存在问题|'
    '确定为|证明了|必然|完全正常|没有风险|无风险|无需复核|无需检查|肯定|保证')


def validate(facts, answer):
    fields = ('diagnosis', 'counterexample', 'check')
    if (type(answer) is not dict or set(answer) != {'focus', *fields}
            or answer['focus'] not in STEPS or answer['focus'] != facts.get('focus')):
        raise ValueError('分析字段或步骤不符')
    for key in fields:
        text = answer[key]
        if (type(text) is not str or not re.fullmatch('[一-鿿，、。]{6,100}', text)
                or len(set(text) - set('，、。')) < 4 or _FORBIDDEN.search(re.sub('[，、。]', '', text))):
            raise ValueError('分析文本不合规')
    if (not re.search('可能|风险|需|疑|缺|尚|不足|难以|无法|待|未|不明|受阻|失败|不一致|不确定', answer['diagnosis'])
            or len({answer[k] for k in fields}) != 3
            or not re.search('若|假如|如果|可能|即使|假设|即便|倘若', answer['counterexample'])
            or not re.match('核对|核查|核实|复核|对照|比对|比较|查看|检查|审阅|对比|查阅', answer['check'])):
        raise ValueError('缺少反例或只读核对建议')
    return dict(answer)
