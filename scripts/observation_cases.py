"""T023 研发专用。在空目录将 PYTHONPATH 指向仓根，显式执行
python3 -B -m scripts.observation_cases --dispatch
仅 Mac 官方客户端，可能计费一次。独占写 observation-cases.json，失败不重发。
空目录只读、拒收工具事件，客户端未证明支持事先禁用全部工具。
candidate 仅表示合成反例成立，需人工复核是否采纳，不推断原机原因或产品收益。
离线复核可传回执 cases 列表给 replay，仅读取其中的 rule 和 steps。
"""
import json
from hashlib import sha256
from pathlib import Path
import sys
import time

from workbench.blind import screen
from workbench.clone import deepseek
from workbench.clone.deputy import _usage

OUTPUT = Path('observation-cases.json')
PROMPT = """仅设计匿名首屏补采反例，禁用工具、文件、命令、代码和操作决策。
首采和补采都曾出现 text+description+policy 漂移，另有结构变化。原因未知。
自主设计3至6个不同的组合，尽量覆盖不同误判机制，包括同页词集合相同但定位变化、
同页风险改变、结构变化。每项断言一种简化规则会误收：该规则判定相同，
但实际存在前台、结构、状态或定位安全差异。只返回JSON二维数组，每行
["规则","变换1","变换2",...]，每行2到4个不同变换，作用于同一棵初始树。
规则枚举：page 仅页面(结构与标题)，words 仅所有文字和描述的集合，
page_words 页面和词集合均相同，text 仅所有text按序，selector 仅按钮原始定位字段。
初始树有静态剩余秒数、会议时刻和一个可用导航按钮(文案帮助，描述更多)。
变换枚举：more 文案改更多，about 文案改关于，help 描述改帮助，info 描述改设置，
pay 描述改支付，disable 按钮禁用，select 按钮选中，rename 更换按钮资源标识，
wrap 给按钮新增父容器，tick 剩余秒数递减，clock 会议时刻改变，leave 前台离开，
focus 按钮焦点改变。每个字段最多改一次。不要解释或输出原始资料。"""

RULES = ('page', 'words', 'page_words', 'text', 'selector')
EDITS = {
    'more': ('text', '更多'), 'about': ('text', '关于'),
    'help': ('content-desc', '帮助'), 'info': ('content-desc', '设置'),
    'pay': ('content-desc', '确认支付'), 'disable': ('enabled', 'false'),
    'select': ('selected', 'true'), 'rename': ('resource-id', 'menu'),
    'focus': ('focused', 'true'),
}
OPTIONS = (*EDITS, 'wrap', 'tick', 'clock', 'leave')
# Existing paired label changes in test_capture_drift, plus single edits.
# Do not count padding a case with ignored focus/countdown changes as novelty.
BASELINE = {frozenset(('about', 'info')), frozenset(('about', 'pay'))}


def _view(steps):
    attrs = {'class': 'Button', 'enabled': 'true', 'clickable': 'true',
             'resource-id': 'help', 'text': '帮助', 'content-desc': '更多'}
    for step in steps:
        if step in EDITS:
            field, value = EDITS[step]
            attrs[field] = value
    timer = '剩余 8 秒' if 'tick' in steps else '剩余 9 秒'
    clock = '会议 12:10' if 'clock' in steps else '会议 12:09'
    static = ''.join(f'<node package="demo" class="TextView" text="{label}"/>'
                     for label in (timer, clock))
    fields = ' '.join(f'{key}="{value}"' for key, value in attrs.items())
    button = f'<node package="demo" {fields}/>'
    if 'wrap' in steps:
        button = f'<node package="demo" class="Layout">{button}</node>'
    xml = f'<hierarchy>{static}{button}</hierarchy>'
    front = 'other' if 'leave' in steps else 'demo'
    view = screen.navigation_view(xml, 'demo', front)
    texts = (timer, clock, attrs['text'])
    return view, texts, set(texts) | {attrs['content-desc']}


def _validate(rows):
    if type(rows) is not list or not 3 <= len(rows) <= 6:
        raise ValueError
    for row in rows:
        if (type(row) is not list or not 3 <= len(row) <= 5 or row[0] not in RULES
                or any(step not in OPTIONS for step in row[1:])):
            raise ValueError
        fields = [EDITS[step][0] if step in EDITS else step for step in row[1:]]
        if len(set(fields)) != len(fields):
            raise ValueError


def replay(cases):
    """Rebuild and recheck without dispatching or trusting recorded results."""
    rows = [[case['rule'], *case['steps']] for case in cases]
    _validate(rows)
    return _verify(rows)


def _verify(rows):
    seen = set()
    results = []
    for rule, *steps in rows:
        before, texts, words = _view([])
        after, fresh_texts, fresh_words = _view(steps)
        original, = before.choices
        if before.barrier or original['reason']:
            raise ValueError
        same_page = bool(after.page and before.page == after.page)
        same_words = words == fresh_words
        restricted = stale = None
        if not after.barrier:
            choice, = after.choices
            restricted = bool(choice['reason'])
            stale = original['selector'] != choice['selector']
        accepts = dict(page=same_page, words=same_words, page_words=same_page and same_words,
                       text=texts == fresh_texts, selector=stale is False)[rule]
        # Same guard as scoped capture: never pair across a barrier or changed state.
        rejects = bool(after.barrier or before.state != after.state)
        # Foreground loss stops inspection before any control can be trusted.
        key = frozenset({'leave'}) if after.barrier else frozenset(steps) - {'tick', 'focus'}
        if not (accepts and rejects):
            result = 'invalid'
        elif key in seen:
            result = 'duplicate'
        elif len(key) < 2 or key in BASELINE:
            result = 'baseline'
        else:
            result = 'candidate'
        if accepts and rejects:
            seen.add(key)
        results.append(dict(rule=rule, steps=steps, simplified_accepts=accepts,
                            strict_rejects=rejects, same_page=same_page, same_words=same_words,
                            changes=list(screen.drift_categories(before, after)),
                            barrier=bool(after.barrier), restricted=restricted,
                            selector_changed=stale, result=result))
    return results


def _dispatch():
    data = PROMPT.encode()
    report = dict(task='T023', route=deepseek.CLIENT, model=deepseek.MODEL,
                  model_source='client_config', input_bytes=len(data),
                  input_sha256=sha256(data).hexdigest(), output_bytes=None,
                  usage={}, usage_check='unknown', fee=None, fee_reason='not_reported',
                  status='unknown', cases=[], counts={}, review='required',
                  client_exit=None, tool_calls=None)
    start = time.monotonic()
    try:
        reply = deepseek.call(PROMPT)
    except deepseek.CallError as error:
        if error.status in ('blocked', 'unknown', 'invalid'):
            report['status'] = error.status
        return report
    finally:
        report['call_ms'] = round((time.monotonic() - start) * 1000)
    report['status'] = 'invalid_receipt'
    if (reply['route'] != deepseek.CLIENT or reply['model'] != deepseek.MODEL
            or reply['model_source'] != 'client_config' or reply['tool_calls'] != 0
            or reply['client_exit'] != 0 or not isinstance(reply['usage'], dict)):
        return report
    report.update(client_exit=reply['client_exit'], tool_calls=reply['tool_calls'],
                  response_sha256=reply['response_sha256'])
    report['usage'], report['usage_check'] = _usage(reply['usage'], client=True)
    content = reply['content']
    report['status'] = 'invalid_answer'
    try:
        raw = content.encode()
        report.update(output_bytes=len(raw), output_sha256=sha256(raw).hexdigest())
        rows = json.loads(content)
        _validate(rows)
    except (ValueError, RecursionError):
        return report
    report['status'] = 'verification_failed'
    try:
        report['cases'] = _verify(rows)
    except (ValueError, TypeError, KeyError, AttributeError):
        return report
    report['counts'] = {name: sum(case['result'] == name for case in report['cases'])
                        for name in ('baseline', 'duplicate', 'invalid', 'candidate')}
    report['status'] = 'completed'
    return report


def main(argv):
    if argv != ['--dispatch'] or sys.platform != 'darwin':
        print('Mac only: python3 -B -m scripts.observation_cases --dispatch', file=sys.stderr)
        return 2
    try:
        with OUTPUT.open('x', encoding='utf-8') as output:
            report = _dispatch()
            json.dump(report, output, indent=2)
    except OSError:
        print('Output unavailable. No automatic retry.', file=sys.stderr)
        return 2
    return 0 if report['status'] == 'completed' else 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
