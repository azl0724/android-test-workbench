"""Render an Android test run as a machine-readable record and two local reports."""

import json
import re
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
    if steps is None:
        return "路径未验证"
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


def _coverage(folder, data):
    exploration = data["exploration"]
    rows = exploration.get("coverage", [])
    pages = exploration.get("pages", [])
    from .business_html import attempt_id, attempt_rows, case_results, projected_rules
    groups = {}
    projected = projected_rules(data)
    for r in projected:
        groups.setdefault(r["assertion_kind"], []).append(r)
    slots = attempt_rows(projected)[0]
    business = [case for case in case_results(projected, slots) if case["record"]["assertion_kind"] == "business"]
    rules = [case for case in business
             if any(a.get("status") != "not_run"
                    for row in case["records"] for a in row.get("attempts", []))]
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
    lines += ["", "## 业务功能验证", ""]
    if not rules:
        lines.append("暂无业务规则结果。")
    def detail_rows():
        # One verdict per case. Keep the raw variants in report.json and
        # show their observations here without promoting them to verdicts.
        for case in business:
            attempts = [a for row in case["records"] for a in row.get("attempts", [])]
            if attempts:
                yield dict(case["record"], status=case["status"], attempts=attempts,
                           verdict_reason=case["reason"])
        for kind, heading in (("navigation_reachability", "自动导航回放"), ("unknown", "分类待定")):
            group = groups.get(kind, [])
            if group:
                count = sum(a["assertion_kind"] == kind for a in slots)
                lines.extend(["", f"## {heading}（不计业务判定）", "", f"尝试次数：{count}。"])
                shown = set()
                for row in group:
                    rid = row.get("rule_id")
                    if rid in shown:
                        continue
                    shown.add(rid)
                    items = [a for a in slots if a["rule"] == rid and a["source_kind"] == kind]
                    reasons = ["同一尝试身份的记录冲突" if a.get("conflict") else "编号待定"
                               for a in items if a.get("conflict") or type(a["attempt"]) is not int]
                    yield dict(row, attempts=[v for a in items for v in a["variants"]],
                               status="unknown" if reasons else row["status"],
                               verdict_reason="；".join(dict.fromkeys(reasons)))

    for row in detail_rows():
        lines += [f"### {_literal(row.get('name', row['rule_id']))}", "",
                  f"规则 {_literal(row['rule_id'])} · {_literal(STATUS.get(row['status'], row['status']))}", ""]
        if row.get("verdict_reason"):
            lines.append("裁决依据：" + _literal(row["verdict_reason"]))
        for attempt in row.get("attempts", []):
            lines.append("- 原始记录：" + _attempt_line(attempt_id(attempt), attempt))
            if attempt.get("steps"):
                lines.append("  - 路径　" + " → ".join(_step(x) for x in attempt["steps"]))
            links = _links(folder, attempt.get("evidence", []))
            if links:
                lines.append("  - " + " · ".join(links))
            if attempt.get("evidence_note"):
                lines.append("  - " + _literal(attempt["evidence_note"]))
        lines.append("")
    if data.get("replay_steps"):
        lines += ["## 故障复测逐步回执", ""]
        for item in data["replay_steps"]:
            lines.append(f"- 第 {_literal(item['attempt'])} 次，第 {_literal(item['position'])} 步："
                         f"{_literal(item['dispatch_state'])}；随后观测 {_literal(item['observed_page'] or '未知')}。")
    lines += ["## 可达页面", ""]
    if "page_evidence" in data:
        lines += ["### 本轮实际页面证据", ""]
        for op in data.get("navigation_dispatches", []):
            lines.append(f"- #{_literal(op['number'])} {_literal(str(op['step']))}："
                         f"最近观测 {_literal(op['last_observed_page'] or '未知')}；"
                         f"请求{'已确认' if op['receipt']=='acknowledged' else '已派发，结果未知'}；"
                         f"随后观测 {_literal(op['subsequently_observed_page'] or '未知')}；变化原因未证。")
        for item in data["page_evidence"]:
            links = _links(folder, [item.get("png"), item.get("xml")])
            lines.append(f"- {_literal(item['phase'])} · 操作 {_literal(item['navigation_operation'])}"
                         f" · {_literal(item['target'])} · " +
                         " · ".join([*links, *([_literal(item['reason'])] if item.get('reason') else [])]))
        if not any(x["phase"] in ("home_observed_again","return") for x in data["page_evidence"]):
            lines.append("- 没有“点击获确认后再次观察到首页”的页面记录。")
        lines.append("")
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
        if row["status"] == "blocked" and "last_observed_page" in row:
            lines.append("  - 最近观测　" + _literal(row["last_observed_page"] or "未知"))
        for i, attempt in enumerate(row.get("attempts", []), 1):
            lines.append("  - " + _attempt_line(i, attempt))
            if attempt.get("exit_observation"):
                lines.append("    - 独立退出观察（不计复现）：" + _literal(attempt["exit_observation"]))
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


def write_report(folder, data, *, html_report=False, rule_definitions=(), live_frames=None):
    """Write to an existing, fresh run directory and preserve earlier report sets."""
    folder = Path(folder).resolve(strict=True)
    if not folder.is_dir() or any(item.name != "evidence" for item in folder.iterdir()):
        raise ValueError("Expected a new run directory containing only its optional evidence folder")
    contents = {"report.json": json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                "coverage.md": "\n".join(_coverage(folder, data)).rstrip() + "\n",
                "issues.md": "\n".join(_issues(folder, data)).rstrip() + "\n"}
    if html_report:
        from .business_html import render
        contents["report.html"] = render(data, run_root=folder, rule_definitions=rule_definitions, live_frames=live_frames)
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
