"""Self-contained private session evidence, not a business pass-rate renderer."""
from html import escape
import re
from .observed_trace import page_evidence, valid_structure, verified_home


_HEADER = """<!doctype html>
<html lang="zh-CN"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>同会话结构证据</title>
<style>
body{margin:2rem auto;max-width:54rem;padding:0 1rem;background:#f3f6fa;color:#172641;
font:16px/1.6 system-ui,sans-serif;overflow-wrap:anywhere}
article,section{margin:1rem 0;padding:1rem;background:white;border-radius:.6rem}
h1,h2,p{margin:.3rem 0}h2{font-size:1.1rem}code,pre{font-size:.88rem}
summary,a{color:#005a74}summary{cursor:pointer}pre{white-space:pre-wrap}
.action{border-left:4px solid #08778a}small{color:#435571}
</style><body><h1>同会话结构证据</h1>
<p>请求写入与动作确认分列。无回执不等于未发送；先后顺序不证明因果。
窗口像素归属未证，未截图。结构 XML 不是原始页面或业务通过证明。</p>"""


def _digest(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None


def _dispatch(value):
    return value if isinstance(value, str) and re.fullmatch('http-[1-9][0-9]{0,9}', value) else '待证'


def _cleanup(data, session):
    state = data.get('cleanup_status', {})
    if not _digest(session) or session != state.get('session'):
        return '同会话收尾待证'
    deleted = state.get('delete_confirmed') is True and state.get('delete_accepted') is False
    terminal = state.get('helper_terminal_verified') is True
    stopped = state.get('server_stopped') is True
    verdict = '租约裁决待证'
    if state.get('quarantined') is True:
        verdict = '租约隔离'
    elif (deleted and terminal and stopped and state.get('clean') is True
          and state.get('quarantined') is False and state.get('watchdog_expired') is False):
        verdict = '租约已确认清理'
    parts = [name + ('已确认' if ok else '待证') for name, ok in
             [('DELETE ', deleted), ('助手终态', terminal), ('服务停止', stopped)]]
    if data.get('cleanup_errors'):
        parts.append('另有收尾异常，详见私有报告')
    return ' · '.join([verdict, *parts])


def _snapshot(event):
    xml = event.get('xml')
    if not valid_structure(event):
        return '<p>结构或摘要不符，未展示 XML。</p>'
    home = verified_home(event)
    label = '首页匹配' if home is True else '与首页不符' if home is False else '未核对首页'
    links = event['links']
    calls = ' → '.join(_dispatch(links.get(k)) for k in ('before','inventory','after'))
    if links.get('shared_focus')=='selection':
        label += ' · 与前一批共用边界前台核验'
    page = event.get('page')
    return (f'<p>{label} · <code>{calls}</code></p>'
            f'<small>页面指纹 {page if _digest(page) else "待证"}</small>'
            f'<details><summary>结构 XML · {xml.count("<node")} 个可见控件</summary>'
            f'<pre>{escape(xml)}</pre><small>SHA-256 {event["sha256"]}</small></details>')


def _assertion(data, trace):
    # This entry admits at most one rule with one expect step and no repeats.
    # Link a receipt to its actual guarded inventory, never to the last page by default.
    rows = data.get('validation', {}).get('coverage', [])
    if not rows:
        return '无断言结果记录'
    pending = '断言回执待核'
    if len(rows) != 1 or len(rows[0].get('attempts', [])) != 1:
        return pending
    attempt = rows[0]['attempts'][0]
    status = attempt.get('status')
    if (type(attempt.get('attempt')) is not int or attempt['attempt'] != 1
            or rows[0].get('status') != status):
        return pending
    if status in ('failed','blocked'):
        return '断言失败' if status == 'failed' else '断言受阻'
    proofs = attempt.get('assertions', [])
    if status != 'passed' or len(proofs) != 1:
        return pending
    proof = proofs[0]['receipt']
    if not (proof.get('schema') == 'android-business-assertion/1'
            and _digest(trace['session']) and proof.get('session') == trace['session']
            and proof.get('package') == data.get('package') and proof.get('operation') == 'expect'
            and type(proof.get('match_count')) is int and proof['match_count'] > 0):
        return pending
    matches = [i for i, e in enumerate(trace['events'],1)
               if e['kind'] == 'snapshot' and e['seq'] == i and e.get('home_verified') is True
               and e['links'] == proof.get('links') and _digest(e['page'])
               and proof.get('observation') == dict(allowed=True, page=e['page'], viewport=0)]
    if len(matches) != 1:
        return pending
    return f'首页断言匹配 · <a href="#s{matches[0]}">观察 #{matches[0]}</a>'


def _stages(index):
    parts = ['<section><h2>页面证据 · 首启提示未测</h2>']
    for key,label in [('first_screen','首屏'),('first_navigation','首次导航'),('back','Back')]:
        item = index[key]
        if key=='first_screen':
            detail = {True:'首页已核对',False:'与首页不符'}.get(item['home_verified'],'首页待核')
        else:
            detail = {'acknowledged':'动作获确认','not_sent':'未发送',
                      'execution_unknown':'执行结果未知'}.get(item['action'],'未观察到动作')
            if item['action']=='acknowledged':
                detail += ' · '+{'different_page_observed':'随后观察到不同页面',
                                'home_observed':'随后再次观察到首页'}.get(item['outcome'],'结果待证')
        ref = '页面未观察到'
        if item['status']=='observed':
            n = item['observation']
            ref = f'<a href="#s{n}">结构 XML #{n}</a> · 截图不可用'
            if 'exploration_observation' in item:
                target = item['exploration_observation']
                ref += f' · <a href="#s{target}">探索目标观察 #{target}</a>'
                if n!=item['immediate_observation']:
                    ref += ' · 与点击后即时观察不一致'
        parts.append(f'<p>{label} · {detail} · {ref}</p>')
    return ''.join([*parts,'</section>'])


def fragment(data):
    """Private evidence body shared by standalone and integrated reports."""
    return render(data).split("<body>", 1)[1].split("</body>", 1)[0]


def render(data):
    trace = data['observed_trace']
    session = trace.get('session')
    events = trace['events']
    command = {'run':'探索', 'retest':'复测'}.get(data.get('mode'), '运行')
    code = data.get('exit_code')
    code = code if type(code) is int and code in (0,1,2) else '未知'
    # Never trust a cached stage verdict when rendering a portable report.
    index = page_evidence(data)
    if index and index['status']!='indexed':
        return (_HEADER+f'<p>{command} · 退出码 {code}</p><p>会话或结构证据不一致，未关联页面。</p>'
                +f'<p>{_cleanup(data,session)}</p></body></html>\n')
    parts = [_HEADER, f'<section><h2>{command} · 退出码 {code}</h2>',
             f'<p>{_assertion(data, trace)}</p>',
             f'<p>{_cleanup(data, session)}</p>',
             f'<small>会话指纹 {session if _digest(session) else "待证"}</small></section>']
    if index:
        parts.append(_stages(index))
    if not events:
        parts.append('<p>没有完整页面观察。</p>')
    for seq, event in enumerate(events, 1):
        if event['kind'] == 'snapshot':
            parts.append(f'<article id="s{seq}"><h2>#{seq} 页面观察</h2>{_snapshot(event)}</article>')
        elif event['kind'] in ('acknowledged','execution_unknown','not_sent'):
            def link(key, n):
                if (type(event.get(key)) is int and event[key] == n and 1 <= n <= len(events)
                        and events[n-1]['seq'] == n and events[n-1]['kind'] == 'snapshot'):
                    return f'<a href="#s{n}">观察 #{n}</a>'
                return '待证'
            op = {'tap':'点击','back':'返回'}.get(event['operation'], '动作')
            if event['kind']!='acknowledged':
                from .observed_trace import delivery_label
                inner = '内层回执已核' if event.get('inner_acknowledged') is True else '内层回执待证'
                physical = _dispatch(event['dispatch_id']) if event.get('dispatch_id') else '无动作 HTTP 编号'
                parts.append(f'<article><h2>#{seq} {op} · {physical}</h2>'
                             f'<p>前序{link("source_observation",seq-1)} · '
                             f'{delivery_label(event)} · {inner}</p></article>')
                continue
            parts.append(f'<article class="action"><h2>#{seq} {op}获确认 · '
                         f'{_dispatch(event.get("dispatch_id"))}</h2>'
                         f'<p>前序{link("source_observation",seq-1)} · '
                         f'后续页面{link("next_observation",seq+1)} · 因果未证</p></article>')
    if trace.get('accounting_errors'):
        from .observed_trace import action_error_lines
        parts.extend('<p>'+line+'</p>' for line in action_error_lines(trace))
        parts.append('<p>动作记账另有错误，详见 report.json 的 observed_trace.accounting_errors。</p>')
    return '\n'.join([*parts, '</body></html>\n'])
