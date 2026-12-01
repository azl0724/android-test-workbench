"""Offline, single-target comparison of schema-1 reports; no device operations."""
from collections import Counter
import json
from pathlib import Path

from .report import _literal


SYSTEM_KINDS = {"ANR", "app_error", "process_crash", "process_anr"}
LABELS = {
    "passed": "同规则本轮验证通过", "reproduced": "本轮仍复现",
    "not_observed": "本轮未观察到原异常", "inconclusive": "本轮受阻或证据不足",
    "not_retested": "本轮未复测",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "JSON 含重复字段")
        result[key] = value
    return result


def load_report(path):
    def invalid_constant(value):
        raise ValueError("JSON 含非有限数值")
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"),
                      object_pairs_hook=_unique_object, parse_constant=invalid_constant)
    require(isinstance(data, dict) and type(data.get("schema")) is int
            and data["schema"] == 1, "不支持的报告 schema")
    require(nonempty(data.get("package")), "报告缺少非空 package")
    require(isinstance(data.get("issues"), list), "报告缺少 issues 数组")
    ids = []
    for item in data["issues"]:
        require(isinstance(item, dict) and nonempty(item.get("id")), "问题缺少有效 ID")
        ids.append(item["id"])
    require(len(ids) == len(set(ids)), "顶层问题 ID 重复")
    return data


def _rows(report, section):
    part = report.get(section)
    require(isinstance(part, dict) and isinstance(part.get("coverage"), list),
            section + " 缺少 coverage")
    require(all(isinstance(row, dict) for row in part["coverage"]), "coverage 条目格式错误")
    return part["coverage"]


def _integer(value):
    return type(value) is int and value >= 0


def _mirror_notes(report):
    """Cross-check mirrors without using them as a second source of counts."""
    notes = []
    for section in ("exploration", "validation"):
        part = report.get(section)
        mirrors = part.get("issues") if isinstance(part, dict) else None
        expected = [item for item in report["issues"]
                    if (item.get("kind") == "business_assertion") == (section == "validation")]
        if not isinstance(mirrors, list) or not all(isinstance(item, dict) for item in mirrors):
            notes.append(section + " issues 镜像缺失或格式错误")
            continue
        # Full records must agree, including counters, paths and attribution.
        # Order is immaterial; duplicate mirror IDs are contradictory evidence.
        ids = [item.get("id") for item in mirrors]
        if (not all(nonempty(item) for item in ids) or len(set(ids)) != len(ids)
                or sorted(mirrors, key=lambda item: item["id"])
                != sorted(expected, key=lambda item: item["id"])):
            notes.append(section + " issues 镜像与顶层 issues 矛盾")
    return notes


def _navigation_path(path):
    if not isinstance(path, list):
        return False
    for action in path:
        if not isinstance(action, dict) or len(action) != 1:
            return False
        if "tap" in action:
            selector = action["tap"]
            if (not isinstance(selector, dict) or not selector
                    or not all(key in {"text", "desc", "id"} and nonempty(value)
                               for key, value in selector.items())):
                return False
        elif action.get("scroll") not in ("up", "down"):
            return False
    return True


def compare_reports(old, current):
    """Derive facts from attempts, retaining failures even in incomplete runs."""
    require(current.get("mode") == "retest", "current 必须为 mode=retest")
    require(old["package"] == current["package"], "package 不匹配")
    binding = current.get("baseline")
    require(isinstance(binding, dict), "缺少 baseline 关联")
    version = old.get("environment", {}).get("version") if isinstance(old.get("environment"), dict) else None
    require(nonempty(old.get("started_at")) and nonempty(version), "旧报告缺少 started_at/version")
    require(binding.get("started_at") == old["started_at"] and binding.get("version") == version,
            "baseline started_at/version 不匹配")
    targets = [item for item in old["issues"] if item["id"] == binding.get("issue")]
    require(len(targets) == 1, "baseline.issue 未匹配唯一旧问题")
    target = targets[0]
    business = target.get("kind") == "business_assertion"
    require(business or target.get("kind") in SYSTEM_KINDS, "不支持的问题种类")
    notes = _mirror_notes(current)
    attempts = []
    row = None
    step = None
    if business:
        rule = target.get("rule_id")
        require(nonempty(rule), "业务问题缺少 rule_id")
        hashes = [report.get("rule_hashes") for report in (old, current)]
        require(all(isinstance(h, dict) and nonempty(h.get(rule)) for h in hashes),
                "缺少非空目标 rule_hash")
        require(hashes[0][rule] == hashes[1][rule], "目标 rule_hash 已改变")
        prefix = "rule:" + rule + ":"
        require(target["id"].startswith(prefix) and target["id"][len(prefix):].isdigit(),
                "业务问题 ID 缺少目标断言位置")
        step = int(target["id"][len(prefix):])
        require(step > 0 and isinstance(target.get("steps"), list)
                and len(target["steps"]) == step + 1, "旧问题缺少目标断言轨迹")
        section = "validation"
        match_row = lambda item: item.get("rule_id") == rule
        match_issue = lambda item: (item.get("kind") == "business_assertion"
                                    and item.get("rule_id") == rule and item["id"] == target["id"])
    else:
        require(target.get("package") == old["package"] and _navigation_path(target.get("path")),
                "系统问题缺少包归属或原路径（空路径 [] 有效）")
        section = "exploration"
        match_row = lambda item: "path" in item and item["path"] == target["path"]
        match_issue = lambda item: (item.get("package") == old["package"]
                                    and item.get("kind") == target["kind"]
                                    and "path" in item and item["path"] == target["path"])
    try:
        rows = _rows(current, section)
        candidates = [item for item in rows if match_row(item)]
        if len(candidates) == 1 and len(rows) == 1:
            row = candidates[0]
            if isinstance(row.get("attempts"), list):
                attempts = row["attempts"]
            else:
                notes.append("缺少有效 attempts 数组")
        else:
            notes.append("缺少唯一目标 coverage 或含额外复测目标")
        other = "exploration" if business else "validation"
        if _rows(current, other):
            notes.append("含额外复测范围")
    except ValueError as error:
        notes.append(str(error))
    matching = [item for item in current["issues"] if match_issue(item)]
    if len(matching) > 1:
        notes.append("目标问题归属有歧义")
    if any(not match_issue(item) for item in current["issues"]):
        notes.append("存在其他问题或归属不匹配的问题")
    if not isinstance(current.get("errors"), list):
        notes.append("缺少 errors 数组")
    elif current["errors"]:
        notes.append("本轮报告含运行错误或中断")
    records = []
    for index, attempt in enumerate(attempts, 1):
        if not isinstance(attempt, dict) or not isinstance(attempt.get("status"), str):
            records.append(dict(number=index, valid=False, failure=False, source=attempt))
            continue
        status = attempt.get("status")
        pos = attempt.get("step")
        valid = failure = False
        if business:
            trace = attempt.get("steps")
            reached = (_integer(pos) and pos >= step and isinstance(trace, list)
                       and len(trace) == pos + 1 and trace[:step + 1] == target["steps"])
            valid = reached and (status in {"passed", "failed"} or (status == "blocked" and pos > step))
            if valid and pos == step and attempt.get("operation") not in {"expect", "expect_absent"}:
                valid = False
            failure = valid and status == "failed" and pos == step
            # A later failure proves the old assertion was reached, but not a passed rule.
            if status == "failed" and not failure:
                notes.append("业务尝试未在原断言得到可归属的通过或失败")
            if status == "blocked":
                notes.append("业务尝试受阻，即使已到达旧断言也不代表完整规则通过")
            if attempt.get("attempt") != index or type(attempt.get("attempt")) is not int:
                valid = failure = False
        else:
            reached = _integer(pos) and pos == len(target["path"])
            valid = reached and status in {"reproduced", "not_observed"}
            failure = valid and status == "reproduced"
            # Reproduction must also be attributed to the same package/kind/path.
            if failure and len(matching) != 1:
                valid = failure = False
        records.append(dict(number=index, valid=bool(valid), failure=bool(failure), source=attempt))
    total = len(records)
    valid = sum(item["valid"] for item in records)
    failures = sum(item["failure"] for item in records)
    if total == 0 or valid != total:
        notes.append("存在受阻、未到达目标或无有效尝试")
    statuses = Counter(a["status"] for a in attempts
                       if isinstance(a, dict) and isinstance(a.get("status"), str))
    if row is not None:
        expected = next(iter(statuses)) if len(statuses) == 1 else "mixed"
        if row.get("status") != expected:
            notes.append("coverage 汇总与逐次结果矛盾")
        # A fully attributed intermittent failure is complete; other mixed runs are not passes.
        if row.get("status") == "mixed" and not (failures and valid == total):
            notes.append("mixed 结果未证明同规则通过")
    for item in matching:
        if any(type(item.get(key)) is not int or item[key] != count
               for key, count in (("attempts", total), ("observed", valid), ("failures", failures))):
            notes.append("问题汇总次数与逐次证据矛盾")
        if not failures:
            notes.append("问题清单存在目标失败但逐次证据未支持")
    if failures and len(matching) != 1:
        notes.append("逐次失败缺少唯一目标问题记录")
    if not business:
        part = current.get(section, {})
        if not isinstance(part, dict):
            part = {}
        summary = part.get("summary")
        limits = part.get("limits")
        if (not isinstance(summary, dict) or type(summary.get("attempts")) is not int
                or summary["attempts"] != total or summary.get("statuses") != dict(statuses)):
            notes.append("系统 summary 与 attempts 矛盾或缺失")
        if (not isinstance(limits, dict) or type(limits.get("repeats")) is not int
                or limits["repeats"] != total):
            notes.append("系统 repeats 与 attempts 矛盾或缺失")
    complete = not notes
    outcome = "inconclusive"
    if failures:
        outcome = "reproduced"
    elif complete:
        outcome = "passed" if business else "not_observed"
    code = 2 if not complete else 1 if failures else 0
    results = []
    for item in old["issues"]:
        results.append(dict(id=item["id"], title=item.get("title", ""),
                            outcome=outcome if item is target else "not_retested"))
    return dict(schema=1, mode="comparison", package=old["package"], baseline=binding,
                current_started_at=current.get("started_at"), target=target["id"],
                outcome=outcome, complete=complete, exit_code=code,
                counts=dict(total=total, valid=valid, failures=failures),
                attempts=records, issues=results, reasons=list(dict.fromkeys(notes)),
                errors=current.get("errors"),
                scope="仅一份旧报告与一次单问题复测；其余旧问题未复测；关联字段不是防篡改指纹")


def markdown(data):
    lines = ["# 离线复测对照", "", "- 范围：" + _literal(data["scope"]),
             "- 应用：" + _literal(data["package"]), "- 目标：" + _literal(data["target"]),
             "- 结论：" + _literal(LABELS[data["outcome"]]),
             "- 完整性：" + ("完整" if data["complete"] else "不完整 / 证据不足"),
             "- 退出码：" + str(data["exit_code"]),
             "- 次数：总尝试 {total} / 有效 {valid} / 失败 {failures}".format(**data["counts"]), "",
             "## 旧问题范围", ""]
    for item in data["issues"]:
        lines.append("- " + _literal(item["id"]) + " · " + _literal(item["title"])
                     + " · " + _literal(LABELS[item["outcome"]]))
    lines += ["", "## 判定与逐次证据", ""]
    lines.extend("- " + _literal(reason) for reason in data["reasons"])
    # Each JSON value stays literal: no input-controlled links or HTML.
    for key in ("baseline", "current_started_at", "errors", "attempts"):
        lines.append("- " + key + "：" + _literal(json.dumps(data[key], ensure_ascii=True, allow_nan=False)))
    return "\n".join(lines) + "\n"


def write_comparison(folder, data):
    folder = Path(folder).absolute()
    require(not any(p.is_symlink() for p in (folder, *folder.parents)), "输出目录路径含链接")
    folder.mkdir(parents=True, exist_ok=True)
    require(folder.is_dir() and not any(folder.iterdir()), "输出目录须为空，保留全部既有文件和链接")
    contents = {"comparison.json": json.dumps(data, ensure_ascii=True, indent=2, allow_nan=False) + "\n",
                "comparison.md": markdown(data)}
    created = []
    try:
        for name, body in contents.items():
            path = folder / name
            with path.open("x", encoding="utf-8", newline="\n") as stream:
                stat = path.stat()
                created.append((path, stat.st_dev, stat.st_ino))
                stream.write(body)
    except BaseException:
        for path, dev, ino in created:
            try:
                stat = path.lstat()
                if (stat.st_dev, stat.st_ino) == (dev, ino):
                    path.unlink()
            except FileNotFoundError:
                pass
        raise


def execute_compare(args):
    old = load_report(args.baseline)
    current = load_report(args.current)
    data = compare_reports(old, current)
    write_comparison(args.output, data)
    return data["exit_code"], args.output
