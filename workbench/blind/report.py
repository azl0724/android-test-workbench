"""Render local evidence. No remote services or spreadsheet dependencies."""
import base64
from html import escape
import io
import re
import xml.etree.ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED
from .common import POLICY, put, read, sha
from .engine import cases_from, feature_rows, load_sealed

HEADER = ['功能 ID','模块','功能','入口','前置条件','操作步骤','预期或观察到的行为',
          '证据（截图、XML）','验证状态','复测结果','未覆盖或失败原因']
LABEL = {'passed':'通过','failed':'失败','blocked':'未覆盖','skipped':'未覆盖',
         'unchanged':'未覆盖','cycle':'未覆盖','new':'未覆盖','observed':'未覆盖'}
NAVIGATION = {'passed': ('matched', '导航一致'), 'failed': ('different', '导航有差异'),
              'blocked': ('blocked', '复测受阻'), 'uncovered': ('uncovered', '未复测')}


DRIFT_LABEL = {'shape': '界面结构', 'heading': '标题', 'control': '控件状态',
               'text': '文字', 'description': '无障碍描述', 'policy': '动作、定位或限制',
               'unknown': '无法区分'}


def _drift_summary(event):
    # Only present fixed labels. Rejected views are deliberately unavailable.
    rows = event.get('drift_checks')
    if not isinstance(rows, list):
        return ''
    from .device import valid_rolls
    if valid_rolls(event.get('rolling_pairs')):
        rows = rows[:1] + [r['changes'] for r in event['rolling_pairs']] + rows[1:2]
    names = ['、'.join(label for key, label in DRIFT_LABEL.items() if key in row)
             for row in rows[:5] if isinstance(row, list)]
    return (' · 截图前后有差异的项目　' + ' / '.join(names) + '（按位置比较，顺序变化可能影响多项）') if names else ''


def foreground_diagnostic(task, run):
    """Only a fixed stage label and probe ordinal, never the foreground package."""
    from .device import FOCUS_LABELS, valid_foreground_check
    check = run.get('foreground_check')
    events = run.get('events')
    if (task.get('profile') != 'explore' or task.get('capture_mode') != 'paired-v1'
            or task.get('status') != 'blocked' or run.get('capture_code') != 'foreground'
            or run.get('frames') != [] or type(run.get('actions')) is not int or run['actions'] != 1
            or type(events) is not list or len(events) != 1 or type(events[0]) is not dict
            or events[0].get('kind') != 'launch' or events[0].get('session_start') is not True
            or not valid_foreground_check(check)):
        return ''
    if 'focus' in check:
        label = FOCUS_LABELS[check['focus']]
        if check['stage'] == 'handoff':
            from .device import LAUNCH_REPLIES, valid_handoff_trace
            summary = f"启动交接第 {check['index']} 次检查，{label}。"
            trace = run.get('handoff_trace')
            if not valid_handoff_trace(trace, check):
                return summary
            timeline = '、'.join(f"{row['ms']} 毫秒（{FOCUS_LABELS[row['focus']]}）"
                                 for row in trace['samples'])
            return summary + f"启动应答{LAUNCH_REPLIES[trace['reply']]}。交接开始后依次为 {timeline}。"
        if check['stage'] == 'precheck':
            return f"补采读取界面树前，{label}。"
        return f"设备端配对返回后，第 {check['index']} 次预读，{label}。"
    stages = {'before_pair': '设备端配对前', 'before_source': '读取界面树前', 'after_source': '读取界面树后', 'after_pair': '设备端配对返回后'}
    attempt = '补采' if events[0].get('resampled') is True else '首采'
    return f"{attempt}第 {check['index']} 次预读，{stages[check['stage']]}发现前台应用与目标不一致。"


def launch_metrics(run):
    """Anonymous, non-actionable observations only. Never feed feature_rows."""
    from .device import valid_diagnostic
    events = run.get('events')
    if (run.get('capture_code') != 'drift' or run.get('frames') != []
            or not isinstance(events, list) or len(events) != 1 or not isinstance(events[0], dict)):
        return {}
    event = events[0]
    data = event.get('launch_diagnostic')
    if (event.get('kind') != 'launch' or event.get('session_start') is not True
            or event.get('resampled') is not True or not valid_diagnostic(data, event.get('drift_checks'))):
        return {}
    first, second = data['windows_ms']
    fields = {'首采间隔（毫秒）': first, '补采间隔（毫秒）': second}
    if 'rolling_pairs' in event:
        from .device import valid_rolls
        if not valid_rolls(event['rolling_pairs']):
            return {}
        fields = {'首采间隔（毫秒）': first}
        for i, row in enumerate(event['rolling_pairs'], 1):
            fields[f'补采窗口 {i}（毫秒）'] = row['ms']
        fields['补采末次间隔（毫秒）'] = second
    if 'device_pairs' in event:
        fields = {label.replace('间隔', '主机调用').replace('窗口 ', '主机调用 '): value
                  for label, value in fields.items()}
    if 'inventory' in data:
        counts = data['inventory']
        fields.update({'独立预读次数': counts['reads'], '首次可点控件': counts['controls'],
                       '各次位置与内容均一致': counts['repeated'],
                       '其中符合导航规则': counts['navigable']})
    return fields


def xlsx(rows):
    """Minimal OOXML with inline strings only (never evaluate screen text as formulas)."""
    buf = io.BytesIO()
    rel = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    main = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    def relationships(typ, dest):
        return (f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                f'<Relationship Id="rId1" Type="{rel}/{typ}" Target="{dest}"/></Relationships>')
    def cell(s):
        safe = escape(re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', str(s))[:32000])
        return f'<c t="inlineStr"><is><t xml:space="preserve">{safe}</t></is></c>'
    cols = ''.join(f'<col min="{i}" max="{i}" width="{n}" customWidth="1"/>'
                   for i,n in enumerate([12,25,32,32,40,62,60,64,16,16,48],1))
    data = ''.join('<row>'+''.join(map(cell,r))+'</row>' for r in [HEADER]+rows)
    with ZipFile(buf,'w',ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml','''<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>''')
        z.writestr('_rels/.rels',relationships('officeDocument','xl/workbook.xml'))
        z.writestr('xl/_rels/workbook.xml.rels',relationships('worksheet','worksheets/sheet1.xml'))
        z.writestr('xl/workbook.xml', f'<workbook xmlns="{main}" xmlns:r="{rel}"><sheets>'
                   '<sheet name="功能需求表" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr('xl/worksheets/sheet1.xml',f'<worksheet xmlns="{main}"><sheetViews><sheetView workbookViewId="0">'
                   '<pane ySplit="1" topLeftCell="A2" state="frozen"/></sheetView></sheetViews>'
                   f'<cols>{cols}</cols><sheetData>{data}</sheetData><autoFilter ref="A1:K{len(rows)+1}"/></worksheet>')
    return buf.getvalue()


def result(r):
    return LABEL[r.get('replay',{}).get('status',r['status'])]


def reason(r):
    return (r.get('replay',{}).get('reason') or r['reason'] or
            ('尚未独立复测' if result(r)=='未覆盖' else ''))


def stats(run):
    rows = feature_rows(run)
    passed = [r for r in rows if result(r)=='通过']
    distinct = {r['to'] for r in passed}
    known = len(rows)
    covered = sum(r['status'] in ('observed','cycle','unchanged') for r in rows)
    deep = any(r['depth'] >= POLICY['minimum_deep_path'] for r in passed)
    separate = (len(run['sessions'])==2 and len({s['alias'] for s in run['sessions']})==2 and
                all(s['cleanup']=='confirmed' for s in run['sessions']))
    enough = (len(distinct) >= POLICY['minimum_unique_features'] and
              len({r['entry']['key'] for r in passed}) >= POLICY['minimum_unique_features'] and deep)
    return dict(passed=len(passed), failed=sum(result(r)=='失败' for r in rows),
                uncovered=sum(result(r)=='未覆盖' for r in rows), distinct_targets=len(distinct),
                discovery=f'{covered}/{known} · {covered/known:.1%}' if known else '0/0 · 不可评估',
                states=len(run['states']), pages=len({s['page'] for s in run['states'].values()}),
                depth=run['depth'], actions=run['actions'], end=run['end'],
                isolated=separate, minimum_met=bool(separate and enough))


def navigation_result(row):
    """A replay compares observations, it has no oracle for business behavior."""
    replay = row.get('replay', {})
    status = NAVIGATION[replay.get('status', 'uncovered')][0]
    return dict(replay, status=status, reason=reason(row),
                scope='navigation', business='unverified')


def row_values(r, target, explore=False):
    replay = r.get('replay', {})
    matched = result(r)=='通过'
    observed = ('观察到 ' + r['observed']+' · '+r['to'] if r.get('to') else '未确认')
    if replay:
        observed += ' / 复测 '+replay['observed']+' · '+replay['actual']
    steps = [s['entry']['label'] for s in r['path']]
    proof = list(dict.fromkeys(r['proof']+replay.get('proof',[])))
    verdict = '已验证' if matched else '推断'
    outcome = result(r)
    if explore:
        verdict = '业务未验证'
        outcome = NAVIGATION[replay.get('status', 'uncovered')][1]
    return [r['id'], r['module'], '访问 '+r['entry']['label'], r['from']+' / '+steps[-1],
            target['package']+' '+target['app_version']+' · 起点 '+r['path'][0]['source'],
            '启动 → '+' → '.join(steps), observed,
            '、'.join(k+'.png / '+k+'.xml' for k in proof),
            verdict, outcome, reason(r)]


def h(v):
    return escape(str(v))


def links(keys):
    return ' '.join(f'<a href="#{h(k)}">{h(k)}</a>' for k in dict.fromkeys(keys))


def _landing_counts(root, view):
    """Read visible hierarchy signals only. Never supply an action or a verdict."""
    from .screen import label_of
    visible, buttons, lists = [], {}, {}
    modal = False

    def visit(node, enabled=True, button=None, container=None):
        nonlocal modal
        if node.get('displayed') == 'false':
            return
        visible.append(node)
        name = node.get('class', '')
        labels = label_of(node)
        modal |= bool(re.search('Dialog|Popup|BottomSheet', name, re.I)) or any(
            re.search(r'发现新版本|立即(?:升级|更新)|关闭(?:升级|更新)提示|同意并继续|不同意', s)
            for s in labels)
        enabled = enabled and node.get('enabled') != 'false'
        if enabled:
            if node.get('scrollable') == 'true' and name.endswith(
                    ('RecyclerView', 'ListView', 'GridView', 'ScrollView', 'LazyColumn')):
                container = node
                lists[container] = {}
            if button is None and node.get('clickable') == 'true':
                button = node
                buttons[button] = set()
            if button is not None:
                buttons[button].update(s.casefold() for s in labels)
                if container is not None and button is not container:
                    lists[container][button] = buttons[button]
        for child in node:
            visit(child, enabled, button, container)

    if root.get('displayed') != 'false':
        for child in root:
            visit(child)
    taps = [e for e in view.choices if e['kind'] == 'tap']
    risk = sum(e['reason'].startswith(('风险操作', '上层控件有风险', '控件或关联区域',
                                       '需输入', '受阻 · 登录')) for e in taps)
    # Text in a list, a single composite button, or a selected ancestor
    # cannot stand in for two distinct navigation controls and a content list.
    in_list = {button for items in lists.values() for button in items}
    tabs = {n: labels for n, labels in buttons.items() if n not in in_list and n not in lists
            and n.get('enabled') == 'true' and len(labels) == 1}
    home = [n for n, labels in tabs.items() if labels & {'首页', '主页', 'home'}]
    category = [n for n, labels in tabs.items() if labels & {'分类', '全部分类', '商品分类', 'categories'}]
    content = any(len({frozenset(labels) for labels in items.values() if labels}) >= 2
                  for items in lists.values())
    candidate = (not modal and not view.notice and len(home) == len(category) == 1
                 and home[0].get('selected') == 'true' and category[0].get('selected') != 'true'
                 and content)
    counts = (f'同包可见节点 {len(visible)}　可点击 {sum(n.get("clickable") == "true" for n in visible)}'
              f'　可滚动 {sum(n.get("scrollable") == "true" for n in visible)}'
              f'　去重后点击入口 {len(taps)}　其中风险受限 {risk}')
    return counts, candidate


def _landing_html(task, run, pairs):
    """Bind only the initial launch and its immediate preparation to embedded bytes."""
    from .device import _device_view, valid_device_pairs, valid_screenshot
    from .screen import dismiss_update
    events = run['events']
    if not events or not pairs:
        return ''
    launch = events[0]
    windows = launch.get('device_pairs')
    package = task.get('package')
    if (not package or package != task['target']['package'] or launch.get('kind') != 'launch'
            or launch.get('stage') != '探索' or launch.get('session_start') is not True
            or launch.get('before') is not None or launch.get('source') is not None
            or not valid_device_pairs(windows) or not windows[-1]['matched']):
        return ''
    parts = []
    for i, pair in enumerate(pairs):
        frame, event = run['frames'][i], events[i]
        name = 'frame-%04d' % (i+1)
        if (frame.get('name') != name or event.get('after') != name or 'error' in event
                or frame.get('front') != package or event.get('barrier') != ''
                or 'xml' not in pair or not valid_screenshot(pair.get('png', b''))):
            break
        try:
            xml = pair['xml'].decode('utf-8')
            view = _device_view(xml, package, 'barrier')
            if (view.state != event.get('target') or any(frame.get(k) != getattr(view, k)
                    for k in ('page', 'state', 'title', 'barrier', 'notice'))):
                break
            counts, home = _landing_counts(ET.fromstring(xml), view)
            dismissal = dismiss_update(view)
        except (RuntimeError, ValueError, ET.ParseError, LookupError):
            break
        title = '关闭升级提示动作后的有效帧' if i else '首次启动有效帧'
        finding = ('检测到首页结构特征（首页选中、独立分类入口及多项内容列表）'
                   if home and not dismissal else '首页未确认')
        if dismissal:
            finding = '检测到可选升级提示，首页未确认'
        parts.append(f'<aside><strong>{title}</strong>　{links([name])}<br>{counts}<br>{finding}</aside>')
        if i or not dismissal or len(events) < 2:
            break
        tap = events[1]
        if (tap.get('kind') != 'tap' or tap.get('stage') != '探索'
                or tap.get('preparation') != 'dismiss_update' or tap.get('entry_key') != dismissal['key']
                or tap.get('label') != dismissal['label'] or tap.get('before') != name
                or tap.get('source') != view.state or 'session_start' in tap):
            break
    if not parts:
        return ''
    note = '关闭升级提示属于准备动作，不计业务入口或复测通过。' if len(parts) == 2 else ''
    return ('<h2>启动页与首页识别</h2>' + ''.join(parts) +
            f'<p>按每帧独立统计。{note}首页结构仅供核对，业务未验证。</p>')


def report(folder, task, run):
    rows = feature_rows(run)
    metrics = stats(run)
    explore = task.get('profile') == 'explore'
    if run.get('plan_sha256'):
        plan = load_sealed(folder,run['plan_sha256'])
    else:
        plan = {'target':task['target'],'cases':cases_from(rows)}
    results = {r['id']: navigation_result(r) if explore else
               r.get('replay', {'status':'uncovered','reason':reason(r)}) for r in rows}
    cases = dict(**plan, results=results, frozen_sha256=run.get('plan_sha256'))
    if explore:
        cases.update(scope='navigation', business='unverified')
        if task['status'] != 'completed':
            metrics['minimum_met'] = False
    put(folder/'cases.json', cases)
    put(folder/'features.xlsx', xlsx([row_values(r,task['target'],explore) for r in rows]))
    html, missing = render_html(folder, task, run, metrics)
    put(folder/'report.html', html)
    metrics['missing'] = missing
    if missing or any('after' not in e for e in run['events']):
        metrics['minimum_met'] = False
    task['summary'] = metrics
    task['artifacts'] = {f:sha((folder/f).read_bytes()) for f in
                         ['features.xlsx','cases.json','report.html','run.json','inputs.json','frozen.json']
                         if (folder/f).is_file()}


def render_html(folder, task, run, metrics):
    explore = task.get('profile') == 'explore'
    scope = '通用探索' if explore else 'B-01'
    match, diff = ('导航一致', '导航有差异') if explore else ('通过', '失败')
    explanation = ('业务未验证。仅比对独立会话中重放的路径与首次观察到的状态。'
                   if explore else '复测通过只证明本次可观察行为一致。')
    sessions = run['sessions']
    if explore:
        sessions = '、'.join(s.get('phase', '会话') + ('已清理' if s['cleanup'] == 'confirmed' else '清理未确认')
                            for s in sessions) or '未建立会话'
    title = h(task['target']['package'])+' · '+h(task['target']['app_version'])
    html = [f'''<!doctype html><html lang="zh"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'">
<title>自动探索 · {title}</title>
<style>body{{font:15px/1.6 system-ui;margin:auto;padding:28px;max-width:1160px;color:#173548}}
h1,h2{{line-height:1.3}}h2{{margin-top:2em}}small{{color:#52697b}}a{{color:#006959}}
article,aside{{border-top:1px solid #cbdbdc;padding:14px 0;overflow-wrap:anywhere}}
strong{{color:#006959}}.red{{color:#a03913}}.stats{{padding:15px;background:#e7f5f1}}
img{{max-width:min(360px,95%);height:auto}}pre{{white-space:pre-wrap;overflow-wrap:anywhere}}:target{{background:#eef7fd}}</style>
<body id="top"><small>ANDROID / {scope}　{h(task["id"])}　{h(task["target"]["model"])}　{h(task["status"])}</small>
<h1>{title}</h1>
<div class="stats">{match} {metrics["passed"]}　{diff} {metrics["failed"]}　未覆盖 {metrics["uncovered"]}
　已发现入口探索率 {h(metrics["discovery"])}<br>页面 {metrics["pages"]}　状态 {metrics["states"]}
　最深 {metrics["depth"]}　探索动作 {metrics["actions"]}　探索耗时 {run["elapsed"]} 秒</div>
<p>结束原因　{h(run["end"])}　{h(task.get("error",""))}</p>
<p>分母按来源状态、控件和动作去重，受阻、跳过、预算未执行只计分母。滚动和返回不计功能。未知入口总量不可评估。
{explanation}未触发的异常、隐藏或不可访问的页面与业务规则仍未验证。</p>
<p>独立会话及清理　{h(sessions)}<br>候选提交　{h(task["commit"])}<br>冻结用例　{h(run.get("plan_sha256","无"))}</p>
<a href="#timeline">前后证据</a>　<a href="#missing">未覆盖</a>''']
    html.append('<h2>功能与复测断言</h2>')
    for r in feature_rows(run):
        vals = row_values(r, task['target'], explore)
        rp = r.get('replay',{})
        color = '' if result(r)=='通过' else 'red'
        html.append(f'<article id="{r["id"]}"><strong class="{color}">{r["id"]}　{h(vals[2])} · {vals[8]} · {vals[9]}</strong>'
                    f'<br>{h(vals[5])}<br>{h(vals[6])} {h(vals[10])}<br>探索 {links(r["proof"])}　复测 {links(rp.get("proof",[]))}</article>')
    if diagnostic := foreground_diagnostic(task, run):
        html.append(f'<h2>首屏前台检查</h2><p>{h(diagnostic)}本次未保存有效帧，不计入覆盖。</p>')
    observed = launch_metrics(run) if explore else {}
    if observed:
        if 'device_pairs' in run['events'][0]:
            html.append('<h2>首屏采样诊断</h2><p>各次配对前后状态均有变化。主机调用包含设备采集、编码和传输，设备内间隔见动作记录。</p>')
        else:
            html.append('<h2>首屏采样诊断</h2><p>截图两侧的界面读取均有变化。间隔从截图前一次界面读取返回算到截图后一次读取返回。</p>')
        html.append('<aside>' + '　'.join(f'{k} {n}' for k, n in observed.items()) + '</aside>')
        if '独立预读次数' in observed:
            html.append('<p>统计来自首次截图配对前的独立预读。未点击、未复测，不计入入口或覆盖。拒收的原件未保存，无法离线重建页面。</p>')
    html.append('<h2 id="missing">未覆盖、跳过与受阻</h2>')
    for r in run['entries']:
        if result(r)=='未覆盖' and (r['entry']['kind']=='tap' or r['reason']):
            html.append(f'<aside>{r["id"]} · {h(r["entry"]["label"])}　{h(reason(r))}　{links(r["proof"])}</aside>')
    html.append('<h2 id="timeline">动作与现场</h2>')
    for i,e in enumerate(run['events'],1):
        before = '会话启动前未采集其他应用' if e.get('session_start') else links([e['before']])
        detail = ''
        if explore and e.get('resampled') is True:
            detail = ' · 首次截图前后状态不同，丢弃该帧并追加一次只读采样'
            if 'rolling_pairs' in e:
                from .device import valid_rolls
                if valid_rolls(e['rolling_pairs']):
                    detail += f"（补采内另丢弃 {len(e['rolling_pairs'])} 个不一致窗口，未重复启动）"
        elif explore and e['kind'] == 'scroll':
            detail = ' · 继续滚动' if e.get('continuation') else ''
            detail += {True: ' · 仍可下滚', False: ' · 已到末端'}.get(e.get('can_scroll_more'), ' · 终点未知')
        elif explore and e['stage'] == '恢复首屏' and 'matched' in e:
            detail = ' · 已匹配首次状态' if e.get('matched') is True else ' · 未确认归位'
        if explore:
            if e.get('preparation') == 'dismiss_update':
                detail += ' · 仅关闭本次升级提示，不计功能'
            detail += _drift_summary(e)
            from .device import valid_device_pairs
            if e.get('session_start') is True and valid_device_pairs(e.get('device_pairs')):
                for j, row in enumerate(e['device_pairs'], 1):
                    outcome = '匹配' if row['matched'] else '丢弃'
                    detail += (f"<br>设备端配对 {j} · {outcome} · 两次读树间隔 {row['interval_ms']} 毫秒"
                               f"（含取图 {row['bitmap_ms']} 毫秒） · 后续编码 {row['encode_ms']} 毫秒"
                               f" · 主机调用共 {row['host_ms']} 毫秒")
        html.append(f'<aside>{i}　{h(e["stage"])} · {h(e["label"])}{detail}　{before} → '
                    + (links([e['after']]) if 'after' in e else '缺少动作后证据')+
                    f'　{h(e.get("error",""))} {h(e.get("barrier",""))} {h(e.get("notice",""))}</aside>')
    html.append('<h2>原始证据</h2>')
    missing = []
    if 'partial' in run:
        fragment = run['partial']
        raw = (folder / fragment['name']).read_bytes()
        if sha(raw)==fragment['xml']:
            data = base64.b64encode(raw).decode()
            html.append(f'<p>截图未完成，已保存现场。<a download="partial.xml" href="data:application/xml;base64,{data}">下载现场 XML</a></p>')
        missing.append('截图缺失')
    pairs = []
    for i, f in enumerate(run['frames']):
        paired = explore and task.get('capture_mode') == 'paired-v1' and i < 2
        if paired:
            pairs.append({})
        k = f['name']
        html.append(f'<article id="{k}"><b>{k} · {h(f["title"])}</b>　<a href="#timeline">返回动作</a><br>')
        for ext,mime in [('png','image/png'),('xml','application/xml')]:
            path = folder/(k+'.'+ext)
            if not path.exists() or sha(data:=path.read_bytes()) != f[ext]:
                missing.append(path.name)
                html.append('<b>证据缺失或已变更</b>')
                continue
            if paired:
                pairs[-1][ext] = data
            b = base64.b64encode(data).decode()
            tag = f'data:{mime};base64,{b}'
            if ext=='png':
                html.append(f'<img loading="lazy" alt="{k}" src="{tag}"><br>')
            else:
                html.append(f'<a download="{k}.xml" href="{tag}">下载 XML</a>')
        html.append('</article>')
    if pairs:
        html.insert(1, _landing_html(task, run, pairs))
    html.append('</body></html>')
    return ''.join(html).encode(), missing
