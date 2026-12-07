"""Static schema-1 business report; assertions and navigation counted separately."""
from collections import Counter
from html import escape
import json
from pathlib import Path, PurePosixPath
from urllib.parse import quote
import stat
import os
import re
import shlex
from copy import deepcopy


def evidence_open_supported():
    return (all(hasattr(os, flag) for flag in ("O_DIRECTORY", "O_NOFOLLOW", "O_NONBLOCK"))
            and os.open in getattr(os, "supports_dir_fd", ()))


def projected_rules(data, rule_definitions=()):
    """Project persisted classification; never infer business from missing provenance."""
    rules = deepcopy(data.get("validation", {}).get("coverage", []))
    hashes = data.get("rule_hashes", {})
    classifications = data.get('rule_classifications', {})
    # Presence survives missing/invalid values: incomplete modern evidence must
    # not acquire the weaker declaration-only legacy meaning.
    modern_report = ('rule_hashes' in data or 'rule_classifications' in data
                     or 'execution_started' in data.get('validation', {})
                     or 'suggested_rules' in data.get('exploration', {})
                     or any('rule_hash' in row for row in rules))
    hashes = hashes if isinstance(hashes, dict) else {}
    classifications = classifications if isinstance(classifications, dict) else {}
    plans = set()
    covered = {r.get("rule_id") for r in rules}
    for rid in dict.fromkeys([*hashes, *classifications]):
        if rid not in covered:
            not_started = data.get('validation', {}).get('execution_started') is False
            if not_started:
                plans.add(rid)
            rules.append(dict(rule_id=rid, status="not_run" if not_started else "unknown", attempts=[],
                              reason="configured_rule_without_coverage" if not_started else "execution_extent_unknown"))
    for rule in rules:
        rid = rule.get('rule_id')
        receipt = classifications.get(rid)
        declared = rule.get('assertion_kind')
        bound_hash = hashes.get(rid)
        if (isinstance(receipt, dict) and receipt.get('source') == 'validated_rule_definition/1'
                and isinstance(bound_hash, str) and re.fullmatch(r'[0-9a-f]{64}', bound_hash)
                and receipt.get('rule_hash') == bound_hash
                and (rule.get('rule_hash') == bound_hash or rid in plans)
                and declared in (None, receipt.get('kind'))
                and all(a.get('assertion_kind', receipt.get('kind')) == receipt.get('kind')
                        for a in rule.get('attempts', []))
                and receipt.get('kind') in ('business', 'navigation_reachability')):
            rule['assertion_kind'] = receipt['kind']
        elif (modern_report or 'rule_hash' in rule or receipt is not None
              or rule.get('assertion_kind') not in ('business', 'navigation_reachability')
              or any(a.get('assertion_kind', declared) != declared for a in rule.get('attempts', []))):
            rule['assertion_kind'] = 'unknown'
        if rule['assertion_kind'] == 'unknown' and rule.get('status') in {'passed', 'failed'}:
            rule['reported_status'] = rule['status']
            rule['status'] = 'unknown'
            rule['reason'] = 'classification_unverified'
    return rules


def local_png(root, parts):
    """Read through no-follow directory descriptors, not a check-then-open path."""
    if not evidence_open_supported():
        return False
    descriptors = []
    try:
        descriptors.append(os.open(Path(root).resolve(strict=True),
                                   os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW))
        for part in parts[:-1]:
            descriptors.append(os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                       dir_fd=descriptors[-1]))
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                     dir_fd=descriptors[-1])
        descriptors.append(fd)
        info = os.fstat(fd)
        return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                and os.read(fd, 8) == b"\x89PNG\r\n\x1a\n")
    except (OSError, ValueError, NotImplementedError):
        return False
    finally:
        for fd in reversed(descriptors):
            os.close(fd)


def case_results(rules):
    """Use explicit schema-1 aggregate status, never vote or choose last attempt."""
    groups = {}
    for index, rule in enumerate(rules):
        key = rule.get("rule_id")
        if not isinstance(key, str) or not key:
            key = ("missing_id", index)
        groups.setdefault(key, []).append(rule)
    results = []
    for key, rows in groups.items():
        rule = rows[0]
        conflict = any(row != rule for row in rows[1:])
        if not conflict and rule.get("assertion_kind") == "navigation_reachability":
            continue
        status = rule.get("status")
        reason = rule.get("reason", "")
        if conflict or not isinstance(key, str):
            status, reason = "unknown", "conflicting_or_missing_case_identity"
        elif status not in {"passed", "failed", "blocked", "not_run", "unknown"}:
            status, reason = "unknown", "missing_or_mixed_final_result"
        elif status in {"passed", "failed"}:
            attempts = rule.get("attempts", [])
            if not attempts or any(a.get("status") != status for a in attempts):
                status, reason = "unknown", "final_result_conflicts_with_or_lacks_attempts"
        elif status == "not_run" and rule.get("attempts"):
            status, reason = "unknown", "not_run_with_attempts"
        results.append({"rule": rule.get("rule_id"), "status": status,
                        "reason": reason, "record": rule})
    return results


def evidence_table(data, rules, run_root):
    """Link only existing regular PNGs under the supplied run's evidence directory."""
    refs = [("run", ref) for ref in data.get("evidence", [])]
    for rule in rules:
        refs.extend((rule.get("rule_id"), ref) for ref in rule.get("evidence", []))
        for number, attempt in enumerate(rule.get("attempts", []), 1):
            number = attempt.get('attempt', number)
            refs.extend((f"{rule.get('rule_id')}/attempt-{number}", ref)
                        for ref in attempt.get("evidence", []))
    for issue in data.get("issues", []):
        refs.extend((issue.get("id"), ref) for ref in issue.get("evidence", []))
    rows = []
    emitted = set()
    for owner, ref in refs:
        if isinstance(ref, str) and isinstance(owner, str):
            if (owner, ref) in emitted:
                continue
            emitted.add((owner, ref))
        reason = "missing_or_unsafe_evidence"
        href = None
        if run_root is not None and isinstance(ref, str):
            parts = ref.split("/")
            # Reject ambiguous URL/path syntax before touching the filesystem.
            if (len(parts) >= 2 and parts[0] == "evidence"
                    and all(p not in {"", ".", ".."} for p in parts)
                    and not any(c in ref for c in "\\:%?#")
                    and not any(ord(c) < 32 or ord(c) == 127 for c in ref)
                    and PurePosixPath(ref).suffix.lower() == ".png"):
                if not evidence_open_supported():
                    reason = "platform_safe_evidence_open_unavailable"
                elif local_png(run_root, parts):
                    href = quote(ref, safe="/")
        if href is not None:
            value = f'<a href="{escape(href, quote=True)}" download>本轮 PNG 文件</a>'
        else:
            value = cell(reason)
        rows.append(f"<tr><td>{cell(owner)}</td><td>{cell(ref)}</td><td>{value}</td></tr>")
    if not rows:
        rows.append("<tr><td colspan='3'>无截图引用；截图缺项</td></tr>")
    return "<section><h2>本轮证据入口（文件存在性，不证明截图内容）</h2><table>" + "".join(rows) + "</table></section>"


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



def render(data, *, run_root=None, rule_definitions=()):
    if data.get("schema") != 1:
        raise ValueError("unsupported business report schema")
    rules = projected_rules(data, rule_definitions)
    attempts, steps, receipts = [], [], []
    seen = {}
    conflicts = set()
    unexecuted = 0
    unexecuted_attempts = 0
    for rule in rules:
        if rule.get('assertion_kind') != 'navigation_reachability':
            planned = rule.get('planned_attempts', 1 if rule.get('status') == 'not_run' else 0)
            pending = rule.get('unexecuted_attempts', 0)
            if type(planned) is not int or type(pending) is not int or min(planned, pending) < 0:
                raise ValueError('invalid planned attempt count')
            unexecuted_attempts += max(pending, planned - len(rule.get('attempts', [])), 0)
        if not rule.get("attempts") and rule.get("assertion_kind") != "navigation_reachability":
            unexecuted += 1
        for number, attempt in enumerate(rule.get("attempts", []), 1):
            number = attempt.get('attempt', number)
            key = (rule.get('rule_id'), number)
            if isinstance(key[0], str) and type(number) is int and number > 0:
                if key in seen:
                    prior, row = seen[key]
                    if prior != (attempt, rule.get('assertion_kind')):
                        conflicts.add(key[0])
                        row.update(status='unknown', assertion_kind='unknown', actual='同一尝试身份的记录冲突')
                        # Preserve the conflicting variant's receipts without counting it again.
                        for group in ("actions", "navigation_actions", "assertions"):
                            for entry in attempt.get(group, []):
                                receipts.append(dict(rule=key[0], attempt=number, position=entry.get("step"),
                                                     kind=group, receipt=entry.get("receipt")))
                    continue
            attempts.append(dict(rule=rule.get("rule_id"), name=rule.get("name"), attempt=number,
                assertion_kind=rule.get("assertion_kind", "business"),
                status=attempt.get("status"), position=attempt.get("step"),
                actual=attempt.get("actual", attempt.get("reason")), expected=attempt.get("expected"),
                evidence_note=attempt.get("evidence_note")))
            if isinstance(key[0], str) and type(number) is int and number > 0:
                seen[key] = ((attempt, rule.get('assertion_kind')), attempts[-1])
            for group in ("actions", "navigation_actions", "assertions"):
                for entry in attempt.get(group, []):
                    receipts.append(dict(rule=rule.get("rule_id"), attempt=number,
                        position=entry.get("step"), kind=group, receipt=entry.get("receipt")))
            for position, step in enumerate(attempt.get("steps", []), 1):
                steps.append(dict(rule=rule.get("rule_id"), attempt=number, position=position, step=step))
    business = [a for a in attempts if a['assertion_kind'] == 'business']
    unclassified = [a for a in attempts if a['assertion_kind'] == 'unknown']
    navigation = [a for a in attempts if a['assertion_kind'] == 'navigation_reachability']
    cases = case_results(rules)
    for case in cases:
        if case['rule'] in conflicts:
            case.update(status='unknown', reason='conflicting_attempt_identity')
    totals = Counter(a["status"] for a in cases)
    passed, failed = totals["passed"], totals["failed"]
    valid = passed + failed
    raw = Counter(a["status"] for a in attempts if isinstance(a.get("status"), str))
    startup = ""
    if data.get("startup_failure_stage") == "device_context_entry":
        exp = data.get('exploration', {})
        contradictory = (attempts or data.get('validation', {}).get('execution_started')
                         or any(exp.get(k) for k in ('pages', 'coverage', 'issues')) or data.get('issues'))
        status_text = ("启动阶段标记与实录矛盾；保留已观察证据。" if contradictory else
                       "工作台设备初始化未完成；尚未进入 UI 测试。用户动作 0，业务断言 0。")
        startup = (f"<p>{status_text}"
                   f"失败点：{cell(data.get('errors', []))}。</p>"
                   "<p>修复环境后以原参数重试；运行参数说明：<code>python -m workbench "
                   + ("retest" if data.get("mode") == "retest" else "run")
                   + " --help</code>。仅复核报告：在归档副本中执行 "
                   "<code>python -m workbench report report.json</code>（需无同名 HTML）。</p>")
        recipe = data.get('retry_recipe', {})
        if isinstance(recipe, dict) and isinstance(recipe.get('argv'), list) and all(
                isinstance(arg, str) for arg in recipe['argv']):
            startup += ("<p>复跑（先重新提供占位参数；输出到新运行目录）：<code>" +
                        cell(shlex.join(['python', '-m', 'workbench', *recipe['argv']])) + "</code></p>")
    rate = f"{passed}/{valid} ({100*passed/valid:.1f}%)" if valid else "无可判定用例"
    unknown = totals["unknown"]
    exploration = data.get("exploration", {})
    sections = [table("唯一业务用例最终判定", [("rule","规则"),("status","最终判定"),
        ("reason","证据缺口"),("record","原始用例记录")], cases),
        table("业务用例尝试明细（不作为分母）", [("rule","规则"),("name","功能"),("attempt","执行序号"),
        ("status","状态"),("position","最终步骤"),("actual","实际结果"),("expected","预期"),
        ("evidence_note","取证缺项")], business),
        table("自动导航回放（仅路径可达，不计入业务通过率）",
              [("rule","规则"),("attempt","执行序号"),("status","状态"),
               ("position","最终步骤"),("actual","实际结果")], navigation),
        table("类型待定尝试（不计入业务分母）", [("rule","规则"),("attempt","执行序号"),
              ("status","原状态"),("actual","实际结果")], unclassified),
        table("自动导航规划缺项",
              [("rule_id","规则"),("status","状态"),("actual","缺项")],
              [r for r in rules if r.get('assertion_kind') == 'navigation_reachability' and not r.get('attempts')]),
        table("实际记录步骤（包含框架重启，不作为用户动作总数）", [("rule","规则"),
            ("attempt","执行序号"),("position","记录序号"),("step","步骤")],steps),
        table("实际动作与断言回执（不另计为用例）", [("rule","规则"),("attempt","执行序号"),
              ("position","规则步骤"),("kind","证据类型"),("receipt","回执")], receipts),
        table("页面清单",[("id","页面"),("title","标题"),("path","路径")],exploration.get("pages",[])),
        table("入口与覆盖范围（不是业务通过）",[("page","页面"),("label","控件/功能"),
            ("path","路径"),("status","状态"),("reason","结果/缺口")],exploration.get("coverage",[])),
        table("问题",[("id","编号"),("kind","类别"),("title","问题"),("expected","预期"),
            ("actual","实际"),("steps","复现路径")],data.get("issues",[]))]
    sections.append(evidence_table(data, rules, run_root))
    return '''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Android 业务测试报告</title><style>
body{font:15px/1.6 system-ui,sans-serif;margin:24px;color:#182334;background:#f5f7fa}
main{max-width:1200px;margin:auto}header,section{background:white;padding:20px;margin-bottom:20px}
.scroll{overflow:auto}table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:8px;border-bottom:1px solid #ddd;vertical-align:top;overflow-wrap:anywhere}
</style><main><header><h1>Android 业务测试报告</h1>''' + (
        f"<p>包：{cell(data.get('package'))} · 模式：{cell(data.get('mode'))}</p>"
        f"<p>原始尝试：通过 {raw['passed']} 次，失败 {raw['failed']} 次（按实录，不等于业务用例数）。</p>"
        f"{startup}"
        f"<p>业务通过率（按唯一用例最终判定）：{rate}；用例 {len(cases)}，通过 {passed}，失败 {failed}，受阻 {totals['blocked']}，"
        f"未执行用例 {totals['not_run']}，未知用例 {unknown}；无尝试规则 {unexecuted}，未执行尝试 {unexecuted_attempts}；导航尝试 {len(navigation)}；"
        f"导航计划 {sum(r.get('assertion_kind') == 'navigation_reachability' and not r.get('attempts') for r in rules)}；业务尝试 {len(business)}。</p>"
        "<p>通过率 = 通过 /（通过 + 失败）。导航可达、点击成功及 CLI 退出码不替代业务断言。"
        "步骤记录可能包含框架恢复，不据此推断 5→8 用户操作变化。</p>"
        f"<p>环境：{cell(data.get('environment',{}))}</p>"
        f"<p>运行错误：{cell(data.get('errors',[]))}</p>"
        f"<p>来源：{cell(data.get('evidence_kind', 'unknown'))}；完整性：{cell(data.get('complete', 'unknown'))}；标题：{cell(data.get('title'))}；App 文本：{cell(data.get('app_text'))}</p>"
        f"<p>证据说明：{cell(data.get('evidence_notes',[]))}。截图内容未核验／未展示；只链接当前本轮目录中检查通过的文件，外部引用不加载；缺图不等于通过。</p>"
        "<p>发现与运行记录见页面、入口和步骤表；业务断言单独计数。unknown、not-run 等原状态保留为未判定，不进入业务分母。</p>"
        "<p>本报告仅投影输入声明，不独立核验回执真实性。HTML 转义不是脱敏；公开前需另行审查输入、环境和错误信息。</p>"
        "</header>" + "".join(sections) + "</main></html>")
