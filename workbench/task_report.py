"""Static task comparison report, with untrusted strings escaped throughout."""
from html import escape
import json
import os
import tempfile
import hashlib
from pathlib import Path
from .task_compare import compare


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_trace(path):
    # One bounded read supplies both the compared data and its recorded digest.
    with Path(path).open("rb") as stream:
        raw = stream.read(2 * 1024 * 1024 + 1)
    require(len(raw) <= 2 * 1024 * 1024, "task trace exceeds 2 MiB")
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, "duplicate JSON field")
            result[key] = value
        return result
    def constant(value):
        raise ValueError("non-finite JSON number")
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=pairs,
                          parse_constant=constant)
    except (RecursionError, UnicodeError) as error:
        raise ValueError("invalid task trace encoding or nesting") from error
    pending = [(data, 0)]
    while pending:
        value, depth = pending.pop()
        require(depth <= 32, "task trace nesting exceeds 32")
        if isinstance(value, dict):
            pending.extend((child, depth + 1) for child in value.values())
        elif isinstance(value, list):
            pending.extend((child, depth + 1) for child in value)
    return data, hashlib.sha256(raw).hexdigest()


def write_task_report(folder, data, old, new):
    folder = Path(folder).absolute()
    root = Path(__file__).resolve().parents[1]
    require(not any(folder.resolve().is_relative_to(root / protected)
                    for protected in ("references", "docs/acceptance")), "输出目录位于受保护的参考或原始验收树")
    require(not any(p.is_symlink() for p in (folder, *folder.parents)), "输出目录路径含链接")
    folder.mkdir(parents=True, exist_ok=True)
    require(folder.is_dir() and not any(folder.iterdir()), "输出目录须为空，保留全部既有文件和链接")
    contents = {"task-comparison.json": json.dumps(data, ensure_ascii=True, indent=2, allow_nan=False) + "\n",
                "task-comparison.html": render(data, old, new)}
    created = []
    # Private, same-filesystem staging: no final name exists before identity is
    # known and both bodies are closed. Hard-link publication never overwrites.
    staging = Path(tempfile.mkdtemp(prefix=".comparison-", dir=folder))
    prepared = []
    try:
        for name, body in contents.items():
            path = staging / name
            stream = path.open("x", encoding="utf-8", newline="\n")
            try:
                try:
                    stat = os.fstat(stream.fileno())
                except OSError:
                    # Preserve the metadata failure even if the alternate
                    # descriptor query works. Cleanup owns only private staging.
                    os.stat(stream.fileno())
                    raise
                with stream:
                    stream.write(body)
                prepared.append((name, stat.st_dev, stat.st_ino))
            finally:
                stream.close()
        for name, dev, ino in prepared:
            path = folder / name
            os.link(staging / name, path)
            created.append((path, dev, ino))
    except BaseException:
        for path, dev, ino in created:
            try:
                stat = path.lstat()
                if (stat.st_dev, stat.st_ino) == (dev, ino):
                    path.unlink()
            except FileNotFoundError:
                pass
        raise
    finally:
        # These names belong to our mode-0700 directory, not public output
        # paths. Their cleanup requires no descriptor metadata to succeed.
        for name in contents:
            (staging / name).unlink(missing_ok=True)
        staging.rmdir()



def execute_task_compare(args):
    old, old_hash = read_trace(args.baseline)
    new, new_hash = read_trace(args.current)
    result = compare(old, new)
    result["input_sha256"] = {"baseline": old_hash, "current": new_hash}
    write_task_report(args.output, result, old, new)
    return result["exit_code"], args.output

def cell(value):
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return escape(str(value) if value is not None else "—", quote=True)


def table(title, columns, rows):
    head = "".join("<th scope='col'>" + cell(label) + "</th>" for key, label in columns)
    body = "".join("<tr>" + "".join("<td>" + cell(row.get(key)) + "</td>" for key, label in columns)
                   + "</tr>" for row in rows)
    if not rows:
        body = f"<tr><td colspan='{len(columns)}'>无记录</td></tr>"
    return f"<section><h2>{cell(title)}</h2><div class='scroll'><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div></section>"




def render(result, old, new):
    if result.get('schema')!='android-task-comparison/1':
        raise ValueError('unsupported task comparison schema')
    comparable=result['comparable']
    headline='比较完成' if comparable else '不可比：未生成步骤差异结论'
    delta=(f"用户动作 {result['baseline']['user_actions']} → {result['current']['user_actions']}"
           f"（增量 {result['user_action_delta']:+d}）" if comparable else '请先解决缺项或条件冲突。')
    parts=[f'<header><p>ANDROID TEST WORKBENCH · TASK COMPARISON</p><h1>{cell(headline)}</h1>'
           f'<p class="delta">{cell(delta)}</p><p>比较完成不表示新版体验更好，也不表示整体工程验收通过。</p></header>']
    parts.append(table('任务与可比条件',[('field','字段'),('old','旧轨迹'),('new','新轨迹')],
        [dict(field=k,old=old.get(k, '未提供'),new=new.get(k, '未提供')) for k in
         ('task','package','version','version_source','evidence_kind','start','data','completion','comparability_basis','completed','action_observation_complete')]))
    if not comparable:
        parts.append(table('未满足条件',[('reason','原因')],[{'reason':r} for r in result['reasons']]))
    categories=('user_action','observation','wait','recovery','retry')
    parts.append(table('分项计数：框架操作不计入用户步骤',
        [('category','类别'),('old','旧轨迹'),('new','新轨迹')],
        [dict(category=k,old=result['baseline']['categories'].get(k,0),new=result['current']['categories'].get(k,0))
         for k in categories]))
    changes=[]
    for change in result['changes']:
        changes.append(dict(kind=change['kind'],old=change['baseline_positions'],new=change['current_positions'],
            after=change['after_baseline_position'],details=[
                dict(side=side,operation=e['operation'],target=e['target'],dispatch=e['id'])
                for side,key in [('旧','baseline_events'),('新','current_events')] for e in change[key]]))
    parts.append(table('逐位置变化（位置从 1 开始）',
        [('kind','类型'),('old','旧位置'),('new','新位置'),('after','在旧步骤之后'),('details','实际操作与定位摘要')],changes))
    for label,trace,metrics in [('旧轨迹',old,result['baseline']),('新轨迹',new,result['current'])]:
        user=[e for e in trace['events'] if e['category']=='user_action']
        parts.append(table(label+'：实际用户动作',
            [('position','位置'),('operation','操作'),('target','定位摘要 / 标识'),('status','回执状态'),
             ('id','派发 ID'),('value_digest','值摘要')],
            [dict(position=i,**e) for i,e in enumerate(user,1)]))
        parts.append(table(label+'：重复交互',
            [('operation','操作'),('positions','原始用户事件位置'),('dispatch_ids','派发 ID'),('count','次数'),('target','定位摘要 / 标识')],
            metrics['repeated_interactions']))
        parts.append(table(label+'：重复操作序列候选（不是页面循环证明）',
            [('period','单元长度'),('repetitions','连续次数'),('user_event_positions','用户事件位置'),
             ('dispatch_ids','实际派发'),('unit','重复单元')],
            metrics.get('repeated_action_sequences', [])))
    parts.append(table('输入证据摘要',[('input','输入'),('sha256','SHA-256')],
                       [dict(input=k,sha256=v) for k,v in result.get('input_sha256',{}).items()]))
    parts.append('<footer><p>定位摘要不是控件名称；此页不推测未知控件的业务含义。'
                 '版本标签与实际安装版本证据分列。可比性仅检查输入声明的起点、数据和完成条件，'
                 '不证明全部隐藏状态一致。输入轨迹声明不是独立设备证明；此入口不执行回放或探索。</p>'
                 '<p>无现场截图时保持缺项，不用此 HTML 代替设备截图。</p></footer>')
    return '''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>任务步骤对比</title><style>
body{font:16px/1.6 system-ui,sans-serif;margin:0;background:#f3f5f8;color:#172235}
main{max-width:1200px;margin:auto;padding:24px}header,section,footer{background:white;padding:24px;margin:0 0 20px;border-radius:10px}
header{border-top:5px solid #2369b4}h1{margin:8px 0;font-size:28px}.delta{font-size:23px;font-weight:700}
h2{font-size:19px}.scroll{overflow:auto}table{border-collapse:collapse;width:100%;font-size:14px}
th,td{border:1px solid #d6dde7;padding:10px;text-align:left;vertical-align:top;overflow-wrap:anywhere;min-width:65px}
th{background:#eef3fa}footer{color:#4e5d72;font-size:14px}@media(max-width:600px){main{padding:10px}header,section,footer{padding:14px}}
</style></head><body><main>'''+''.join(parts)+'</main></body></html>'
