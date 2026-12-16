"""Execute one queued, single-session Clone App lifecycle.

The queue owns the lease, proof files and independent replay. The Appium port
must re-check scope and identity *before* every action, restore temporary inputs
on exit and reject ambiguous, external, account, payment, permission or send UI.
It may raise Blocked with a public reason. Never include raw UI text in errors.
Each receipt contains before/after proof descriptors and facts. safe=True
attests to those checks, including complete inventories and an offline fixture.
'visible' is observation only, even after a lost create reply. 'cleanup' must
freshly re-check the exact inventory delta and deletion target before acting.
"""
import json
from pathlib import Path
import re
from unicodedata import normalize

CHAIN = json.loads(Path(__file__).with_name('contract.json').read_bytes())['chain']
OPS = ('home', 'add', 'select', 'create', 'visible', 'launch', 'write',
       'back', 'isolation', 'restart', 'cleanup')
STEPS = (
    '在工作台选择已核实的离线测试应用，记录原应用摘要与首页完整分身清单',
    '点首页唯一的添加克隆入口，打开选取页',
    '在选取页定位并仅选择该测试应用，清除临时搜索输入',
    '使用本轮唯一测试名创建一个分身，只提交一次',
    '在首页重新读取完整分身清单，按本轮测试名比对差集',
    '从唯一新增项启动测试分身，核实分身身份',
    '仅在测试分身内写入本轮标记并重新读取',
    '返回 Clone App 首页并重新读取分身清单',
    '只读核对原测试应用的摘要及标记',
    '确认测试分身进程已停止，重开同一分身，核对进程标识并读取标记',
    '重新核实本轮新增项，仅删除该项，复查首页、临时输入与原应用',
)
EXPECTED = (
    '首页完整可读，测试名未占用，原应用为已核实的离线夹具',
    '已进入应用选择页',
    '所选应用与基线夹具一致',
    '收到本次测试分身的创建回执',
    '与基线相比仅多出本轮唯一分身',
    '前台为本轮测试分身',
    '再次读取的值精确等于本轮标记',
    '首页清单仍仅比基线多出本轮测试分身',
    '原应用摘要与基线一致且没有本轮标记',
    '停止已确认，重开同一分身后进程标识变化且仍可读到本轮标记',
    '测试分身已移除，清单、原应用和临时输入均已恢复',
)


class Blocked(Exception):
    """Unsafe or insufficiently evidenced. Argument must be safe for reports."""


class _Mismatch(Exception):
    """An observation, as opposed to missing evidence, contradicts the case."""


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and value.isprintable()


def _valid_token(token):
    return _text(token) and re.fullmatch(r'ATW[0-9a-f]{16}', token)


def check_input(kind, value, *, token, fixture, scoped, reversible):
    """The adapter supplies the actual field's scope, never a user-provided flag."""
    if (not _valid_token(token) or scoped is not True or reversible is not True or
            not _text(fixture) or not _text(value) or len(value) > 128):
        raise Blocked('无法核实输入目标或恢复条件')
    if kind == 'search' and value in (fixture, token):
        return
    if kind in ('option', 'marker') and value == token:
        return
    raise Blocked('输入不属于测试搜索、本次分身选项或测试标记')


def _inventory(facts):
    items = facts.get('inventory')
    if not isinstance(items, list) or not all(map(_text, items)):
        raise Blocked('没有可核实的完整分身清单')
    names = [normalize('NFKC', item.strip()).casefold() for item in items]
    if len(set(names)) != len(items):
        raise Blocked('分身名称不唯一，无法证明归属')
    return tuple(sorted(items))


def _expect(facts, field, value, message):
    actual = facts.get(field)
    if type(actual) is not type(value):
        raise Blocked('缺少有效观测值，无法确认' + message)
    if actual != value:
        raise _Mismatch(message + '，实际与预期不符')


def _assess(op, facts, token, base):
    if op == 'home':
        if (facts.get('offline') is not True or not _text(facts.get('fixture'))
                or not _text(facts.get('original'))):
            raise Blocked('未确认离线夹具或缺少原应用数据基线')
        _expect(facts, 'home', True, '首页可见')
        items = _inventory(facts)
        if any(normalize('NFKC', s.strip()).casefold() == token.casefold() for s in items):
            raise Blocked('测试名在基线中已存在')
        base.update(inventory=items, original=facts['original'], fixture=facts['fixture'])
        return f'已核对离线夹具与原应用摘要，首页基线共 {len(items)} 项'
    if op == 'add':
        _expect(facts, 'picker', True, '选择页可见')
    if op == 'select':
        _expect(facts, 'fixture', base['fixture'], '测试夹具身份一致')
        _expect(facts, 'selected', True, '唯一测试夹具已选中')
    if op == 'create' and base.get('paired'):
        label = facts.get('clone')
        from .controls import FIXTURE
        if label not in (FIXTURE, FIXTURE+'(1)', token) or label in base['inventory']:
            raise Blocked('新增分身身份不明确')
        base['label'] = label
    if op in ('create', 'visible', 'launch', 'write', 'restart', 'cleanup'):
        _expect(facts, 'clone', base.get('label', token), '本次分身身份一致')
    if op == 'create':
        _expect(facts, 'created', True, '创建已确认')
    if op == 'back':
        _expect(facts, 'home', True, '已返回首页')
    if op in ('visible', 'back'):
        if _inventory(facts) != tuple(sorted((*base['inventory'], base.get('label', token)))):
            raise _Mismatch('新增项不是唯一测试分身或既有清单发生变化')
        return f'首页清单共 {len(base["inventory"]) + 1} 项，仅增加本轮测试分身'
    if op == 'restart':
        _expect(facts, 'stopped', True, '已确认停止')
        _expect(facts, 'process_changed', True, '进程标识已变化')
    if op in ('launch', 'restart'):
        _expect(facts, 'opened', True, '已打开测试分身')
    if op == 'launch' and base.get('paired'):
        _expect(facts, 'initial_marker', 'EMPTY', '新建分身初始标记应为空，检测到旧数据')
    if op in ('write', 'restart'):
        _expect(facts, 'marker', token, '回读标记与写入值一致')
    if op in ('isolation', 'cleanup'):
        _expect(facts, 'original', base['original'], '原应用摘要未变')
    if op == 'isolation':
        _expect(facts, 'marker_absent', True, '原应用中无本轮标记')
    if op == 'cleanup':
        if _inventory(facts) != base['inventory']:
            raise _Mismatch('删除后分身清单与基线不符')
        _expect(facts, 'restored', True, '测试前状态已恢复')
    return (PAIRED_EXPECTED if base.get('paired') else EXPECTED)[OPS.index(op)]


def _proof(value):
    if (not isinstance(value, dict) or set(value) != {'name', 'xml', 'png'} or
            not all(isinstance(v, str) for v in value.values()) or
            not re.fullmatch(r'[a-zA-Z0-9_-]+', value['name']) or
            not all(re.fullmatch(r'[0-9a-f]{64}', value[k]) for k in ('xml', 'png'))):
        raise Blocked('前后截图或 XML 的证据描述缺失或无效')
    return value.copy()


PAIRED_STEPS = (
    '核对首页与任务清单，扫描安装前选择页，临时安装同一测试包并读取原应用空标记',
    STEPS[1],
    '比对完整清单和唯一新增应用，重新打开选择页并选择同一行',
    '核实测试应用名称，点击一次克隆，核对创建回执与实际新增名称',
    '再次独立采集首页，核对仅增加本轮创建的分身',
    *STEPS[5:10],
    '在新进程中清除本轮精确标记，仅删除该分身，核对任务、原应用及首页',
)
PAIRED_EXPECTED = (
    '首页与任务基线可读，测试应用未预装，安装后原始标记为空',
    *EXPECTED[1:5],
    '本次分身已打开，初始标记为空',
    *EXPECTED[6:10],
    '本轮标记和分身已移除，原应用与清单已还原，临时包移除和会话关闭另核回执',
)


def _case(index, *, paired=False):
    conditions = {
        'home': '独占工作台会话，离线测试夹具和本轮新标记',
        'visible': '已尝试创建，仅按本轮标记读取清单核实归属',
        'cleanup': '仅清理已核实归属的本轮新增项',
    }
    if paired:
        conditions['visible'] = '本轮已收到创建回执，记录了唯一新增分身名称'
    steps, expected = (PAIRED_STEPS, PAIRED_EXPECTED) if paired else (STEPS, EXPECTED)
    return dict(id=f'L{index+1:02}', module='分身全链路', label=CHAIN[index],
                precondition=conditions.get(OPS[index], f'本轮 L{index:02} 已通过'),
                steps=list(steps[:index+1]), expected=expected[index],
                runnable=False, status='blocked', reason='未执行', first=None, replay=None)


def run(port, token: str, *, progress=None) -> list[dict]:
    """One pass only. A passed first observation is pending independent replay."""
    session = getattr(port, 'session', None)
    paired = getattr(port, 'paired', False) is True
    cases = {op: _case(i, paired=paired) for i, op in enumerate(OPS)}
    base, frames = {'paired': paired}, set()
    creation_unknown = False

    def step(op):
        row = cases[op]
        if progress:
            progress(row['id'], 'running')
        passed = observe(op)
        if progress:
            progress(row['id'], 'passed' if passed else row['status'])
        return passed

    def observe(op):
        nonlocal creation_unknown
        row = cases[op]
        observation = None
        try:
            if not _valid_token(token):
                raise Blocked('本轮测试名无效')
            if not _text(session) or port.session != session:
                raise Blocked('缺少或变更工作台会话')
            try:
                receipt = port.perform(op, token)
            except Blocked:
                # A refusal is different from a lost acknowledgement.
                raise
            except Exception:
                if op == 'create':
                    creation_unknown = True
                raise
            if op == 'create':
                creation_unknown = True
            if port.session != session or not isinstance(receipt, dict):
                raise Blocked('工作台会话变化或缺少动作回执')
            facts = receipt.get('facts')
            if op == 'create' and isinstance(facts, dict) and (
                    facts.get('blocked') or facts.get('safe') is False or
                    facts.get('created') is False or (not paired and facts.get('clone', token) != token)):
                creation_unknown = False
            if isinstance(facts, dict) and _text(facts.get('blocked')) and not (
                    receipt.get('before') and receipt.get('after')):
                raise Blocked(facts['blocked'])
            before, after = (_proof(receipt.get(k)) for k in ('before', 'after'))
            i = OPS.index(op)
            previous = cases[OPS[i-1]]['first'] if i else None
            if ((before['name'] in frames and (not previous or before != previous['after'])) or
                    after['name'] in frames or after['name'] == before['name']):
                raise Blocked('前后证据重复或帧的摘要发生变化')
            frames.update((before['name'], after['name']))
            observation = dict(session=session, before=before, after=after, passed=False)
            if not isinstance(facts, dict):
                raise Blocked('缺少独立观测事实')
            if _text(facts.get('blocked')):
                raise Blocked(facts['blocked'])
            if facts.get('safe') is not True or facts.get('blocked'):
                raise Blocked('未确认动作范围、唯一定位或数据归属')
            actual = _assess(op, facts, token, base)
            if op == 'create':
                creation_unknown = False
        except _Mismatch as exc:
            row.update(status='failed', reason=str(exc), runnable=True)
        except Blocked as exc:
            row['reason'] = str(exc) or '操作受阻'
        except Exception:
            # Raw transport diagnostics may contain serials or UI contents.
            row['reason'] = '操作或采样中断，结果未知，未重发'
        else:
            observation.update(passed=True, actual=actual)
            row.update(first=observation, runnable=True, reason='本轮通过，待独立复测')
            return True
        if observation is not None:
            observation['actual'] = row['reason']
            row['first'] = observation
        return False

    owned = False
    for op in OPS[:-1]:
        if not step(op):
            if op == 'create' and creation_unknown and not paired:
                # Never repeat create. Only an exact observed delta permits cleanup.
                owned = step('visible')
            for later in list(cases.values())[OPS.index(op)+1:]:
                if later['reason'] == '未执行':
                    later['reason'] = cases[op]['id'] + ' 未通过，未执行后续操作'
            break
        if op == 'visible':
            owned = True

    if owned:
        step('cleanup')
    elif creation_unknown or cases['create']['first'] is not None:
        cases['cleanup']['reason'] = '未确认唯一新增项归属，禁止删除，需核实残留'
    return list(cases.values())
