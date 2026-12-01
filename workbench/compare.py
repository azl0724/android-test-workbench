"""Offline, single-target comparison of schema-1 reports; no device operations."""
from collections import Counter
import json
import os
import tempfile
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
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"),
                          object_pairs_hook=_unique_object, parse_constant=invalid_constant)
    except RecursionError as error:
        raise ValueError("JSON 嵌套过深") from error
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


def _rows(report, section, notes):
    part = report.get(section)
    require(isinstance(part, dict) and isinstance(part.get("coverage"), list),
            section + " 缺少 coverage")
    if any(not isinstance(row, dict) for row in part["coverage"]):
        notes.append(section + " coverage 条目格式错误")
    return [row for row in part["coverage"] if isinstance(row, dict)]


def _integer(value):
    return type(value) is int and value >= 0


def _assertion_operation(description):
    if isinstance(description, str):
        for label, operation in (("应显示 ", "expect"), ("应消失 ", "expect_absent")):
            if description.startswith(label) and description[len(label):].strip():
                return operation
    return None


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
                or json.dumps(sorted(mirrors, key=lambda item: item["id"]), sort_keys=True)
                != json.dumps(sorted(expected, key=lambda item: item["id"]), sort_keys=True)):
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
    for report in (old, current):
        environment = report.get("environment")
        if isinstance(environment, dict) and "package" in environment and environment["package"] != old["package"]:
            notes.append("environment.package 与报告包归属矛盾")
    if type(current.get("exit_code")) is not int or current["exit_code"] not in (0, 1):
        notes.append("来源报告退出状态非完整结果")
    elif current.get("errors") == []:
        # retest reports whole-run issues, not just the selected old assertion.
        # A later assertion failure may produce source=1 while comparison=2.
        expected_source = 1 if current["issues"] else 0
        if current["exit_code"] != expected_source:
            notes.append("来源 exit_code 与本轮整体问题证据矛盾")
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
        require(_assertion_operation(target["steps"][-1]) is not None, "旧问题缺少有效目标断言")
        identity = dict(rule_id=rule, rule_hash=hashes[0][rule], step=step,
                        operation=_assertion_operation(target["steps"][-1]))
        section = "validation"
        match_row = lambda item: item.get("rule_id") == rule
        match_issue = lambda item: (item.get("kind") == "business_assertion"
                                    and item.get("rule_id") == rule and item["id"] == target["id"])
    else:
        require(target.get("package") == old["package"] and _navigation_path(target.get("path")),
                "系统问题缺少包归属或原路径（空路径 [] 有效）")
        section = "exploration"
        identity = dict(package=old["package"], kind=target["kind"], path=target["path"])
        match_row = lambda item: "path" in item and item["path"] == target["path"]
        match_issue = lambda item: (item.get("package") == old["package"]
                                    and item["id"] == target["id"]
                                    and item.get("kind") == target["kind"]
                                    and "path" in item and item["path"] == target["path"])
    try:
        rows = _rows(current, section, notes)
        candidates = [item for item in rows if match_row(item)]
        if len(rows) != 1:
            notes.append("含额外复测目标")
        if len(candidates) == 1:
            row = candidates[0]
            if isinstance(row.get("attempts"), list):
                attempts = row["attempts"]
            else:
                notes.append("缺少有效 attempts 数组")
        else:
            notes.append("缺少唯一目标 coverage 或含额外复测目标")
        other = "exploration" if business else "validation"
        if _rows(current, other, notes):
            notes.append("含额外复测范围")
    except ValueError as error:
        notes.append(str(error))
    matching = [item for item in current["issues"] if match_issue(item)]
    if len(matching) > 1:
        notes.append("目标问题归属有歧义")
    others = [item for item in current["issues"] if not match_issue(item)]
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
            if valid and status in {"passed", "failed"}:
                operation = _assertion_operation(trace[-1])
                valid = operation is not None and attempt.get("operation") == operation
            failure = valid and status == "failed" and pos == step
            # A later failure proves the old assertion was reached, but not a passed rule.
            if status == "failed" and not valid:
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
    if business:
        traces = [r["source"] for r in records if r["valid"]]
        for index, left in enumerate(traces):
            for right in traces[index + 1:]:
                a, b = left["steps"], right["steps"]
                shared = min(len(a), len(b))
                if (a[:shared] != b[:shared]
                        or (left["status"] == "passed" and len(a) < len(b))
                        or (right["status"] == "passed" and len(b) < len(a))):
                    notes.append("同 hash 规则的完整轨迹或执行前缀矛盾")
    # Other assertion failures in this same rule are real, separate issues, not
    # additional target failures. Validate their attribution against the trace.
    for item in others:
        related = False
        if business and item.get("kind") == "business_assertion" and item.get("rule_id") == rule:
            suffix = item["id"][len(prefix):] if item["id"].startswith(prefix) else ""
            pos = int(suffix) if suffix.isdigit() else 0
            failed = [r["source"] for r in records if r["valid"]
                      and r["source"].get("status") == "failed" and r["source"].get("step") == pos]
            observed = sum(r["valid"] and (r["source"]["step"] > pos or
                           (r["source"]["step"] == pos and r["source"]["status"] != "blocked")) for r in records)
            related = (pos > step and bool(failed) and all(a["steps"] == item.get("steps") for a in failed)
                       and all(type(item.get(k)) is int and item[k] == n
                               for k, n in (("attempts", total), ("observed", observed), ("failures", len(failed)))))
        if not related:
            notes.append("存在其他问题或归属不匹配的问题")
    if business and not failures and any(r["valid"] and r["source"]["status"] == "failed" for r in records):
        notes.append("原断言通过但同规则其他断言失败，未证明整条规则通过")
    if business:
        for record in records:
            source = record["source"]
            if (record["valid"] and source["status"] == "failed" and source["step"] > step
                    and not any(i["id"] == prefix + str(source["step"]) for i in others)):
                notes.append("后续断言失败缺少对应问题记录")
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
        if "occurrences" in item and (type(item["occurrences"]) is not int or item["occurrences"] != failures):
            notes.append("occurrences 与逐次失败证据矛盾")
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
                or not isinstance(summary.get("statuses"), dict)
                or not all(_integer(n) for n in summary["statuses"].values())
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
                current_started_at=current.get("started_at"), target=target["id"], identity=identity,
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
    for key in ("baseline", "identity", "current_started_at", "errors", "attempts"):
        lines.append("- " + key + "：" + _literal(json.dumps(data[key], ensure_ascii=True, allow_nan=False)))
    return "\n".join(lines) + "\n"


def write_comparison(folder, data):
    folder = Path(folder).absolute()
    root = Path(__file__).resolve().parents[1]
    require(not any(folder.resolve().is_relative_to(root / protected)
                    for protected in ("references", "docs/acceptance")), "输出目录位于受保护的参考或原始验收树")
    require(not any(p.is_symlink() for p in (folder, *folder.parents)), "输出目录路径含链接")
    folder.mkdir(parents=True, exist_ok=True)
    require(folder.is_dir() and not any(folder.iterdir()), "输出目录须为空，保留全部既有文件和链接")
    contents = {"comparison.json": json.dumps(data, ensure_ascii=True, indent=2, allow_nan=False) + "\n",
                "comparison.md": markdown(data)}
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


def execute_compare(args):
    old = load_report(args.baseline)
    current = load_report(args.current)
    data = compare_reports(old, current)
    write_comparison(args.output, data)
    return data["exit_code"], args.output
