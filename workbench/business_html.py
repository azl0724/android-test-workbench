"""Static schema-1 business report; assertions and navigation counted separately."""
from collections import Counter
from html import escape
import json
import hashlib
import base64
from pathlib import Path, PurePosixPath
from urllib.parse import quote
import stat
import os
import re
import shlex
from copy import deepcopy
from . import retry_contract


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
    # A case ID has one evidence class. Never credit a single favorable row
    # while another row for that ID contradicts it or lacks a valid binding.
    kinds = {}
    for row in rules:
        kinds.setdefault(row.get('rule_id'), set()).add(row['assertion_kind'])
    for row in rules:
        if len(kinds[row.get('rule_id')]) > 1:
            row.setdefault('reported_status', row.get('status'))
            row.update(assertion_kind='unknown', status='unknown',
                       reason='conflicting_case_classification')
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


def case_results(rules, attempts_by_identity=None):
    """Use explicit schema-1 aggregate status, never vote or choose last attempt."""
    if attempts_by_identity is None:
        attempts_by_identity = attempt_rows(rules)[0]
    invalid = {a["rule"] for a in attempts_by_identity if a.get("conflict")}
    unidentified = {a["rule"] for a in attempts_by_identity if type(a["attempt"]) is not int}
    groups = {}
    for index, rule in enumerate(rules):
        key = rule.get("rule_id")
        if not isinstance(key, str) or not key:
            key = ("missing_id", index)
        groups.setdefault(key, []).append(rule)
    results = []
    for key, rows in groups.items():
        rule = rows[0]
        # A disputed navigation slot stays in the attempt projection. Splitting
        # its variants across coverage rows cannot create a business case.
        if all(row.get("assertion_kind") == "navigation_reachability" for row in rows):
            continue
        conflict = any(row != rule for row in rows[1:])
        status = rule.get("status")
        reason = rule.get("reason", "")
        attempts = rule.get("attempts", [])
        if conflict or not isinstance(key, str):
            status, reason = "unknown", "conflicting_or_missing_case_identity"
        elif key in invalid:
            status, reason = "unknown", "conflicting_attempt_identity"
        elif (key in unidentified and status in ("passed", "failed")
              and ("rule_hash" in rule or any(a != attempts[0] for a in attempts[1:]))):
            status, reason = "unknown", "missing_attempt_identity"
        elif status not in {"passed", "failed", "blocked", "not_run", "unknown"}:
            status, reason = "unknown", "missing_or_mixed_final_result"
        elif status in {"passed", "failed"}:
            if not attempts or any(a.get("status") != status for a in attempts):
                status, reason = "unknown", "final_result_conflicts_with_or_lacks_attempts"
        elif status == "not_run" and rule.get("attempts"):
            status, reason = "unknown", "not_run_with_attempts"
        results.append({"rule": rule.get("rule_id"), "status": status,
                        "reason": reason, "record": rule, "records": rows if conflict else [rule]})
    return results


def attempt_id(record):
    value = record.get('attempt')
    return value if type(value) is int and value > 0 else '编号待定'


def fault_attempt_counts(data, exp, total):
    """Legacy replay_fault emits one row for the selected issue, not additive rows."""
    baseline = data.get('baseline') or {}
    issue_id = baseline.get('issue') if isinstance(baseline, dict) else None
    issues = [i for i in exp.get('issues', []) if isinstance(i, dict) and i.get('id') == issue_id]
    if (not issue_id or len(issues) != 1 or issues[0].get('package') != data.get('package')
            or issues[0].get('kind') not in ('ANR', 'app_error')
            or not isinstance(issues[0].get('path'), list)):
        return Counter()
    issue = issues[0]
    rows = [r for r in exp.get('coverage', []) if isinstance(r, dict)
            and r.get('path') == issue['path'] and r.get('issue_id', issue_id) == issue_id
            and r.get('label') == issue.get('title')]
    # Copies corroborate a slot; never add slots across divergent copies.
    common = None
    for row in rows:
        attempts = row.get('attempts')
        slots = {}
        for pos, a in enumerate(attempts if isinstance(attempts, list) else [], 1):
            if not isinstance(a, dict) or a.get('status') not in (
                    'reproduced','not_reproduced','not_observed','blocked'):
                continue
            if a.get('issue_id', issue_id) != issue_id or a.get('path', issue['path']) != issue['path']:
                continue
            number = a.get('attempt', pos)
            if type(number) is int and 1 <= number <= total:
                # Numbered attempts have an explicit identity. Old archives instead
                # carry the process-exit observation; cosmetic differences are not IDs.
                detail = a.get('exit_detail')
                identity = (('attempt', number) if 'attempt' in a else
                            ('exit', detail) if isinstance(detail, str) and detail.strip()
                            else ('unidentified',))
                value = (a['status'], identity)
                slots[number] = value if slots.get(number, value) == value else None
        facts = {(n, v) for n, v in slots.items() if v is not None}
        common = facts if common is None else common & facts
    # Identical unnumbered records also lack independent attempt identity.
    return Counter(status for status, _ in {v for _, v in (common or ())})


def validated_recipe(data):
    """Never echo untrusted argv until every slot has a permitted meaning."""
    if data.get("session_creation") == "unknown":
        return None
    recipe = data.get('retry_recipe')
    if not isinstance(recipe, dict):
        return None
    encoded = json.dumps(recipe, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    if data.get('retry_recipe_digest') != hashlib.sha256(encoded).hexdigest():
        return None
    argv, needed = recipe.get('argv'), recipe.get('reenter')
    mode, package = data.get('mode'), data.get('package')
    if (not isinstance(argv, list) or not argv or not all(isinstance(x, str) for x in argv)
            or argv[0] != mode or mode not in ('run', 'retest')
            or recipe.get('package', package if mode == 'run' else None) != package
            or not isinstance(package, str) or not re.fullmatch(r'[A-Za-z][\w]*(?:\.[A-Za-z][\w]*)*', package)
            or not isinstance(needed, list) or not all(isinstance(x, str) for x in needed)):
        return None
    private = {'--serial', '--rules'}
    manifest = data.get('retry_input_rule_hashes')
    selected = data.get('rule_hashes')
    if (not isinstance(manifest, dict) or not isinstance(selected, dict)
            or any(not isinstance(v, str) or not re.fullmatch('[0-9a-f]{64}', v)
                   or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}', k)
                   for k, v in manifest.items())
            or any(manifest.get(k) != v for k, v in selected.items())
            or (mode == 'run' and manifest != selected)):
        return None
    order, explicit = data.get('retry_input_order'), data.get('retry_requires_serial')
    try:
        token = retry_contract.encode(order, explicit)
    except ValueError:
        return None
    if Counter(order) != Counter(manifest.values()) or explicit != ('--serial' in needed):
        return None
    required = {'--repeats', '--report-retry'}
    if manifest or data.get('rule_classifications'):
        required.add('--rules')
    limits = {'--repeats': (1,20)}
    if mode == 'run':
        required.update(('--package','--max-pages','--max-depth','--max-actions'))
        limits.update({'--max-pages':(1,500),'--max-depth':(0,20),'--max-actions':(0,2000)})
    else:
        required.update(('--report','--issue','--expected-package'))
        private.update(('--report','--issue'))
    seen, refill = set(), []
    i = 1
    while i < len(argv):
        flag = argv[i]
        i += 1
        if flag in seen:
            return None
        seen.add(flag)
        if flag == '--html-report':
            continue
        if i >= len(argv):
            return None
        value = argv[i]
        i += 1
        if flag in private or (mode == 'run' and flag == '--check-saved-item' and flag in needed):
            if value != 'REENTER_' + flag[2:].upper().replace('-', '_'):
                return None
            refill.append(flag)
        elif flag in limits:
            lo, hi = limits[flag]
            if not re.fullmatch(r'[0-9]{1,4}', value) or not lo <= int(value) <= hi:
                return None
        elif mode == 'run' and flag == '--package' and value == package:
            continue
        elif flag == '--report-retry' and value == token:
            continue
        elif mode == 'retest' and flag == '--expected-package' and value == package:
            continue
        elif (mode == 'run' and flag == '--check-saved-item' and
              package == 'dev.workbench.fixture.reader' and value in ('Atlas','Harbor')):
            continue
        else:
            return None
    return argv if required <= seen and refill == needed else None


def evidence_table(data, rules, run_root):
    """Link only existing regular PNGs under the supplied run's evidence directory."""
    refs = [("run", ref) for ref in data.get("evidence", [])]
    for rule in rules:
        refs.extend((rule.get("rule_id"), ref) for ref in rule.get("evidence", []))
        for number, attempt in enumerate(rule.get("attempts", []), 1):
            number = attempt_id(attempt)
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



def page_observations(data, live_frames):
    items = []
    for row in data.get("page_evidence", []):
        seq, target = row.get("navigation_operation"), row.get("target")
        xml = row.get("structure_xml")
        valid = isinstance(xml, str) and hashlib.sha256(xml.encode()).hexdigest() == row.get("xml_sha256")
        pixels = None
        if live_frames and type(seq) is int and all(isinstance(row.get(k), str)
                for k in ("session_sha256", "target", "png_sha256")):
            pixels = live_frames.get((row["session_sha256"], seq, target, row["png_sha256"]))
        items.append(f"<h3>#{cell(seq)} {cell(row.get('phase'))} · {cell(target)}</h3>"
                     + ("<pre>"+cell(xml)+"</pre>" if valid else "<p>未附可核对的结构 XML</p>")
                     + ('<img alt="本轮已验证窗口" src="data:image/png;base64,'
                        + base64.b64encode(pixels).decode("ascii")+'">' if pixels else
                        "<p>未展示窗口图："+cell(row.get("reason") or "无同轮像素输入")+"</p>"))
    return (table("实际派发与页面观察（变化原因未证）",
                  [("number","派发序号"),("step","请求"),("last_observed_page","最近观测"),
                   ("receipt","请求回执"),("subsequently_observed_page","随后观测")],
                  data.get("navigation_dispatches", []))
            + "<section><h2>本轮页面证据</h2>"+"".join(items)+"</section>")


def attempt_rows(rules):
    """One slot per valid rule/ordinal; preserve conflicting observations separately."""
    attempts, steps, receipts = [], [], []
    seen = {}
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
        for attempt in rule.get("attempts", []):
            number = attempt_id(attempt)
            key = (rule.get('rule_id'), number)
            if isinstance(key[0], str) and type(number) is int and number > 0:
                if key in seen:
                    prior, row = seen[key]
                    if prior != (attempt, rule.get('assertion_kind')):
                        row["variants"].append(attempt)
                        row.update(status='unknown', assertion_kind='unknown', conflict=True,
                                   actual={'原因':'同一尝试身份的记录冲突','实录':row["variants"]})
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
                evidence_note=attempt.get("evidence_note"), variants=[attempt],
                source_kind=rule.get("assertion_kind","business")))
            if number == '编号待定' or not isinstance(key[0], str) or not key[0]:
                attempts[-1].update(status='unknown', assertion_kind='unknown',
                                    actual={'身份':'编号待定','实录':attempt.get('status'),
                                            '实际':attempts[-1]['actual']})
            if isinstance(key[0], str) and type(number) is int and number > 0:
                seen[key] = ((attempt, rule.get('assertion_kind')), attempts[-1])
            for group in ("actions", "navigation_actions", "assertions"):
                for entry in attempt.get(group, []):
                    receipts.append(dict(rule=rule.get("rule_id"), attempt=number,
                        position=entry.get("step"), kind=group, receipt=entry.get("receipt")))
            for position, step in enumerate(attempt.get("steps", []), 1):
                steps.append(dict(rule=rule.get("rule_id"), attempt=number, position=position, step=step))
    return attempts, steps, receipts, unexecuted, unexecuted_attempts


def render(data, *, run_root=None, rule_definitions=(), live_frames=None):
    if data.get("schema") != 1:
        raise ValueError("unsupported business report schema")
    rules = projected_rules(data, rule_definitions)
    attempts, steps, receipts, unexecuted, unexecuted_attempts = attempt_rows(rules)
    business = [a for a in attempts if a['assertion_kind'] == 'business']
    unclassified = [a for a in attempts if a['assertion_kind'] == 'unknown']
    navigation = [a for a in attempts if a['assertion_kind'] == 'navigation_reachability']
    cases = case_results(rules, attempts)
    totals = Counter(a["status"] for a in cases)
    passed, failed = totals["passed"], totals["failed"]
    valid = passed + failed
    raw = Counter(a["status"] for a in attempts if isinstance(a.get("status"), str))
    startup = ""
    if data.get("startup_failure_stage") == "device_context_entry":
        exp = data.get('exploration', {})
        summary = exp.get('summary') or {}
        observed = {k: summary[k] for k in ('pages','actions','navigation_operations')
                    if isinstance(summary, dict) and type(summary.get(k)) is int and summary[k] > 0}
        if data.get('mode') == 'retest' and isinstance(summary, dict):
            if type(summary.get('attempts')) is int and summary['attempts'] > 0:
                observed['attempts'] = summary['attempts']
            statuses = summary.get('statuses')
            if isinstance(statuses, dict):
                observed.update({k:v for k,v in statuses.items() if k in
                                ('reproduced','not_reproduced','not_observed','blocked')
                                and type(v) is int and v > 0})
        contradictory = (attempts or observed or data.get('validation', {}).get('execution_started')
                         or any(exp.get(k) for k in ('pages', 'coverage', 'issues')) or data.get('issues'))
        status_text = ("启动阶段标记与实录矛盾；保留已观察证据。" if contradictory else
                       "工作台设备初始化未完成；尚未进入 UI 测试。用户动作 0，业务断言 0。")
        startup = (f"<p>{status_text}"
                   f"失败点：{cell(data.get('errors', []))}。</p>"
                   + ("<p>原会话待核实；未取得收尾依据。参数说明：<code>python -m workbench "
                      if data.get("session_creation") == "unknown" else
                      "<p>修复环境后以原参数重试；运行参数说明：<code>python -m workbench ")
                   + ("retest" if data.get("mode") == "retest" else "run")
                   + " --help</code>。仅复核报告：在归档副本中执行 "
                   "<code>python -m workbench report report.json</code>（需无同名 HTML）。</p>")
        if observed:
            startup += '<p>已有探索摘要：' + cell(observed) + '</p>'
        argv = validated_recipe(data)
        if argv:
            startup += ("<p>复跑（先重新提供占位参数；输出到新运行目录）：<code>" +
                        cell(shlex.join(['python', '-m', 'workbench', *argv])) + "</code>。"
                        "重填字段（每个值作为一个 argv 参数）：" + cell(data['retry_recipe']['reenter']) + "</p>")
            if '--check-saved-item' in data['retry_recipe']['reenter']:
                startup += "<p>示例：把书名占位替换为单个参数；命令行写作 <code>--check-saved-item 'Demo Book'</code>。</p>"
        elif 'retry_recipe' in data:
            startup += '<p>复跑记录与报告或重填约束不符，复跑不可用。</p>'
    exp = data.get('exploration') or {}
    summary = exp.get('summary') or {}
    if data.get('mode') == 'retest' and isinstance(summary, dict):
        statuses = summary.get('statuses')
        total = summary.get('attempts')
        if (isinstance(statuses, dict) and type(statuses.get('reproduced')) is int
                and statuses['reproduced'] > 0 and type(total) is int and total > 0):
            actual = fault_attempt_counts(data, exp, total)
            n = sum(actual.values())
            label = ('缺失' if not n else '冲突' if n > total or
                     any(v > statuses.get(k, 0) for k, v in actual.items()) else
                     '完整' if n == total and actual == Counter(statuses) else '部分')
            startup += (f"<p>故障复现 {statuses['reproduced']} 次（摘要）；"
                        f"逐次明细{label} {n}/{total}；非业务断言。</p>")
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
            ("path","路径"),("status","状态"),("reason","结果/缺口")]
            + ([("last_observed_page","最近观测")] if "page_evidence" in data else []),exploration.get("coverage",[])),
        table("问题",[("id","编号"),("kind","类别"),("title","问题"),("expected","预期"),
            ("actual","实际"),("steps","复现路径")],data.get("issues",[]))]
    exits = [a["exit_observation"] for row in exploration.get("coverage", [])
             for a in row.get("attempts", []) if isinstance(a.get("exit_observation"), dict)]
    if exits:
        sections.append(table("独立退出观察（不计复现）", [("attempt","尝试"),("step","步骤"),
                              ("kind","类型"),("detail","退出记录")], exits))
    sections.append(evidence_table(data, rules, run_root))
    from .observed_trace import initial_result, initial_label
    first=initial_result(data)
    if first is not None:
        intro='<h2>首次只读观察</h2><p>'+initial_label(first)+'</p>'
        if first!='unverified':
            row=data['initial_observation']
            intro+='<p>会话摘要：'+cell(row['event']['session'])+'；请求：'+cell(row['event']['links'])+'</p>'
            intro+=table('目标包可见控件（非导航许可）',[('index','序号'),('enabled','启用'),
                ('clickable','可点击'),('checkable','可切换'),('scrollable','可滚动'),
                ('item','控件摘要'),('selectors','选择器摘要与唯一性')],row['controls'])
        sections.insert(0,intro+'<p>清退记录：'+cell(data.get('cleanup_status'))+'</p>')
    if data.get("observed_trace"):
        from .observed_html import fragment
        sections.append(fragment(data))
    elif isinstance(data.get("page_evidence"), list):
        sections.append(page_observations(data, live_frames))
    elif data.get("page_evidence_scope") == "issue_retest_without_navigation_observer":
        sections.append("<p>本次仅复测指定问题；未采集导航页面 XML 或窗口图。步骤与断言见本次复测记录。</p>")
    return '''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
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
        f"<p>证据说明：{cell(data.get('evidence_notes',[]))}。异常附件的截图内容未核验／未展示；只链接当前本轮目录中检查通过的文件，外部引用不加载；缺图不等于通过。</p>"
        "<p>发现与运行记录见页面、入口和步骤表；业务断言单独计数。unknown、not-run 等原状态保留为未判定，不进入业务分母。</p>"
        "<p>本报告仅投影输入声明，不独立核验回执真实性。HTML 转义不是脱敏；公开前需另行审查输入、环境和错误信息。</p>"
        "</header>" + "".join(sections) + "</main></html>")
