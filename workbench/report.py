"""Render an Android test run as a machine-readable record and two local reports."""

import json
import os
import re
import sys
import tempfile
import unicodedata
from collections import Counter
from pathlib import Path, PurePosixPath
from urllib.parse import quote


STATUS = {
    "explored": "已探索", "same_page": "界面未变化", "skipped": "未深入",
    "blocked": "受阻", "failed": "失败", "passed": "验证通过", "mixed": "多次结果不同",
    "reproduced": "已复现", "not_observed": "本轮未观察到", "not_reproduced": "本轮未复现",
}
LIMITS = {"max_pages": "页面上限", "max_depth": "深度上限",
          "max_actions": "尝试入口上限", "repeats": "重复次数"}


def _literal(value):
    # A single line and a backtick delimiter longer than any run in the app text
    # keep markup, autolinks and raw HTML literal in GitHub flavored Markdown.
    text = "".join(" " if unicodedata.category(c) in {"Cc", "Cf", "Zl", "Zp"} else c
                   for c in str(value))
    text = " ".join(text.split()) or "—"
    fence = chr(96) * (1 + max((len(run) for run in re.findall(r"\x60+", text)), default=0))
    return fence + " " + text + " " + fence


def _step(value):
    if not isinstance(value, dict):
        return _literal(value)
    if "tap" in value and isinstance(value["tap"], dict):
        return "点击 " + "、".join(_literal(f"{key}={v}") for key, v in value["tap"].items())
    if "scroll" in value:
        return "滚动 " + _literal({"down": "向下", "up": "向上"}.get(value["scroll"], value["scroll"]))
    return "读取原始记录中的操作"


def _path(steps):
    return " → ".join(["启动首页", *(_step(step) for step in steps)])


def _header(title, data):
    env = data.get("environment", {})
    mode = {"run": "探索与验证", "retest": "问题复测"}
    lines = [f"# {title}", "", "[功能覆盖清单](coverage.md) · [问题清单](issues.md) · [原始记录](report.json)", "",
             f"- 应用 {_literal(data['package'])}，版本 {_literal(env.get('version', '未知'))}",
             f"- 设备 {_literal(env.get('model', '未知'))}，Android {_literal(env.get('android_version', '未知'))}",
             f"- 运行方式 {_literal(mode.get(data.get('mode'), data.get('mode', '未知')))}",
             f"- 开始 {_literal(data.get('started_at', '未知'))}，结束 {_literal(data.get('finished_at', '未知'))}"]
    baseline = data.get("baseline")
    if baseline:
        lines.append(f"- 复测原问题 {_literal(baseline.get('issue', '未知'))}，"
                     f"原记录时间 {_literal(baseline.get('started_at', '未知'))}")
    if data.get("errors"):
        lines.extend(["", "### 运行中断", "", *("- " + _literal(s) for s in data["errors"])])
    return lines


def _links(folder, paths):
    links = []
    for path in paths:
        if not isinstance(path, str) or "\\" in path or any(ord(c) < 32 for c in path):
            continue
        rel = PurePosixPath(path)
        if not rel.parts or rel.parts[0] != "evidence" or ".." in rel.parts or ":" in path:
            continue
        label = {".png": "截图", ".xml": "界面树"}.get(rel.suffix.lower())
        if not label:
            continue
        file = (folder / rel).resolve()
        if not file.is_relative_to(folder / "evidence") or not file.is_file():
            continue
        links.append(f"[{label} {len(links) + 1}]({quote(rel.as_posix(), safe='/')})")
    return links


def _attempt_line(i, item):
    label = STATUS.get(item["status"], item["status"])
    parts = [f"第 {i} 次", _literal(label)]
    if item.get("step") is not None:
        parts.append("步骤 " + _literal(item["step"]))
    reason = item.get("actual") or item.get("reason")
    if reason:
        parts.append(_literal(reason))
    return " · ".join(parts)


def _trace_lines(trace):
    lines = ["", "## 同会话观察顺序", "",
             "仅记录目标应用可见控件的结构投影；窗口像素归属未证，未截图。"
             "动作确认与后续观察分列，因果未证。", ""]
    for event in trace['events']:
        seq = _literal(event['seq'])
        if event['kind']=='snapshot':
            home = {True:' · 首页匹配', False:' · 与首页不符'}.get(event.get('home_verified'),'')
            lines.append(f"- {seq} 观察 {_literal(event['links']['inventory'])}{home} · "
                         f"结构 XML 摘要 {_literal(event['sha256'])}")
        elif event['kind'] in ('execution_unknown','not_sent'):
            from .observed_trace import delivery_label
            inner = '内层回执已核' if event.get('inner_acknowledged') is True else '内层回执待证'
            physical = _literal(event['dispatch_id']) if event.get('dispatch_id') else '无动作 HTTP 编号'
            lines.append(f"- {seq} {_literal(event['operation'])} {physical} · "
                         f"前序观察 {_literal(event['source_observation'])} · "
                         f"{delivery_label(event)} · {inner}")
        elif event['kind']=='acknowledged':
            nxt = event['next_observation']
            after = '后续页面待证' if nxt is None else '随后观察 '+_literal(nxt)
            lines.append(f"- {seq} {_literal(event['operation'])} 获确认 "
                         f"{_literal(event['dispatch_id'])} · 前序观察 "
                         f"{_literal(event['source_observation'])} · {after}")
    if trace.get('accounting_errors'):
        from .observed_trace import action_error_lines
        lines.extend(action_error_lines(trace))
        lines.append('动作记账另有错误，详见 report.json 的 observed_trace.accounting_errors。')
    return lines


def _coverage(folder, data, *, html_ready=False):
    exploration = data["exploration"]
    rows = exploration.get("coverage", [])
    pages = exploration.get("pages", [])
    rules = data["validation"].get("coverage", [])
    lines = _header("功能覆盖清单", data)
    lines += ["", "## 结果概览", "",
              f"发现 {len(pages)} 个页面状态，记录 {len(rows)} 项入口结果，执行 {len(rules)} 条业务规则。"]
    labels = Counter(row["status"] for row in rules)
    if labels:
        lines.append("业务规则汇总：" + "，".join(f"{_literal(STATUS.get(k, k))} {n} 条" for k, n in labels.items()) + "。")
    else:
        lines.append("本次没有业务规则得到验证。")
    if exploration.get("limits"):
        lines.append("运行预算：" + "，".join(f"{_literal(LIMITS.get(k, k))} {_literal(v)}"
                                              for k, v in exploration["limits"].items()) + "。")
    if data.get('observed_trace'):
        if html_ready:
            lines += ['', '[查看同会话结构证据](observed-home.html)']
        lines += _trace_lines(data['observed_trace'])
    lines += ["", "## 业务功能验证", ""]
    if not rules:
        lines.append("暂无业务规则结果。")
    for row in rules:
        lines += [f"### {_literal(row['name'])}", "",
                  f"规则 {_literal(row['rule_id'])} · {_literal(STATUS.get(row['status'], row['status']))}", ""]
        for i, attempt in enumerate(row.get("attempts", []), 1):
            lines.append("- " + _attempt_line(i, attempt))
            if attempt.get("steps"):
                lines.append("  - 路径　" + " → ".join(_step(x) for x in attempt["steps"]))
            links = _links(folder, attempt.get("evidence", []))
            if links:
                lines.append("  - " + " · ".join(links))
            if attempt.get("evidence_note"):
                lines.append("  - " + _literal(attempt["evidence_note"]))
        lines.append("")
    lines += ["## 可达页面", ""]
    for page in pages:
        lines.append(f"- {_literal(page['title'])} · {_literal(page['id'])} · {_path(page.get('path', []))}")
    if not pages:
        lines.append("本轮未登记页面。")
    lines += ["", "## 入口与覆盖缺口", "",
              "“已探索”记录走过的导航路径。功能的预期结果见上方业务验证。", ""]
    titles = {p["id"]: p["title"] for p in pages}
    for row in rows:
        title = titles.get(row.get("page"), "启动或复测")
        lines += [f"- {_literal(STATUS.get(row['status'], row['status']))}　{_literal(row['label'])}",
                  f"  - 起点　{_literal(title)}；路径　{_path(row.get('path', []))}",
                  "  - 结果　" + _literal(row.get("reason", "未记录原因"))]
        for i, attempt in enumerate(row.get("attempts", []), 1):
            lines.append("  - " + _attempt_line(i, attempt))
    if not rows:
        lines.append("本轮未记录可达入口。")
    return lines


def _issues(folder, data):
    issues = data["issues"]
    lines = _header("问题清单", data)
    lines += ["", "## 本轮结果", "", f"共记录 {len(issues)} 个问题。"]
    if not issues:
        lines.append("请结合[功能覆盖清单](coverage.md)核对实际验证的范围和受阻项。")
    rules = {r["rule_id"]: r for r in data["validation"].get("coverage", [])}
    for issue in issues:
        lines += ["", f"### {_literal(issue['title'])}", "",
                  "- 问题编号　" + _literal(issue["id"]),
                  "- 严重程度　" + _literal(issue.get("severity", "待评估")),
                  "- 预期结果　" + _literal(issue.get("expected", "待确认")),
                  "- 实际结果　" + _literal(issue.get("actual", "待确认"))]
        counts = (issue.get("failures"), issue.get("observed"), issue.get("attempts"))
        if all(isinstance(x, int) for x in counts):
            lines.append(f"- 复现情况　{counts[0]}/{counts[1]} 次有效观察，总运行 {counts[2]} 次。")
        if issue.get("attribution"):
            lines.append("- 归属依据　" + _literal(issue["attribution"]))
        lines += ["", "**复现步骤**", ""]
        steps = issue.get("steps", issue.get("path", []))
        if issue.get("kind") != "business_assertion":
            steps = ["保留数据并重启应用", *steps]
        lines.extend(f"{i}. {_step(s)}" for i, s in enumerate(steps, 1))
        attempts = rules.get(issue.get("rule_id"), {}).get("attempts", [])
        if attempts:
            lines.extend(["", "**各次运行**", ""])
            lines.extend("- " + _attempt_line(i, a) for i, a in enumerate(attempts, 1))
        lines.extend(["", "**现场证据**", ""])
        links = _links(folder, issue.get("evidence", []))
        lines.append(" · ".join(links) if links else "未保存可链接的截图或界面树。")
        for note in dict.fromkeys([a["evidence_note"] for a in attempts if a.get("evidence_note")]
                                  + ([issue["evidence_error"]] if issue.get("evidence_error") else [])):
            lines.append("- " + _literal(note))
    if data.get("evidence_notes"):
        lines.extend(["", "## 证据采集记录", "", *("- " + _literal(n) for n in data["evidence_notes"])])
    return lines


def write_report(folder, data):
    """Write to an existing, fresh run directory and preserve earlier report sets."""
    folder = Path(folder).resolve(strict=True)
    if not folder.is_dir() or any(item.name != "evidence" for item in folder.iterdir()):
        raise ValueError("Expected a new run directory containing only its optional evidence folder")
    contents = {"report.json": json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                "coverage.md": "\n".join(_coverage(folder, data)).rstrip() + "\n",
                "issues.md": "\n".join(_issues(folder, data)).rstrip() + "\n"}
    created = []
    try:
        for name, body in contents.items():
            path = folder / name
            with path.open("x", encoding="utf-8", newline="\n") as stream:
                created.append(path)
                stream.write(body)
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    if not data.get('observed_trace'):
        return
    # The core reports are complete. Only publish the optional link after
    # the HTML has closed successfully. Never roll back original facts.
    phase='observed_html'
    try:
        from .observed_html import render
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            page=Path(temp)/'observed-home.html'
            page.write_text(render(data),encoding='utf-8',newline='\n')
            os.link(page,folder/page.name)
            phase='coverage_link'
            md=Path(temp)/'coverage.md'
            md.write_text('\n'.join(_coverage(folder,data,html_ready=True)).rstrip()+'\n',
                          encoding='utf-8',newline='\n')
            os.replace(md,folder/md.name)
    except (Exception,KeyboardInterrupt) as exc:
        error=dict(phase=phase,type=type(exc).__name__)
        diagnostics=[(phase,error['type'])]
        try:
            with tempfile.TemporaryDirectory(dir=folder) as temp:
                sidecar=Path(temp)/'report-errors.json'
                sidecar.write_text(json.dumps([error]),encoding='utf-8')
                os.link(sidecar,folder/sidecar.name)
        except (Exception,KeyboardInterrupt) as secondary:
            diagnostics.append(('diagnostic_write_failed',type(secondary).__name__))
        # TextIOWrapper may retain a failed write and try again at interpreter
        # shutdown, replacing the actual exit status with 120. Do not enqueue
        # these optional lines in the process stderr buffer or flush other work.
        try:
            message=''.join(f'derived_report_error: {stage} {kind}\n' for stage,kind in diagnostics)
            try:
                fd=sys.stderr.fileno()
            except (AttributeError,OSError):
                sys.stderr.write(message)  # e.g. a caller's StringIO capture
            else:
                os.write(fd,message.encode('ascii','backslashreplace'))
        except (Exception,KeyboardInterrupt):
            pass
        if isinstance(exc,KeyboardInterrupt):
            raise
