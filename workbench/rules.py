"""Run explicit, repeatable business checks against an installed Android app."""

import json
import hashlib
import os
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ATTR = {"text": "text", "desc": "content-desc", "id": "resource-id"}
ASSERTIONS = {"expect", "expect_absent"}
RULE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def rule_kind(rule, package):
    """Classify a validated definition, independently of its exact evidence hash."""
    steps = rule['steps']
    if (len(steps) >= 2 and set(steps[-1]) == {'expect'}
            and all(len(s) == 1 and next(iter(s)) in {'tap', 'back', 'scroll'} for s in steps[:-1])):
        anchor = steps[-1]['expect']
        identity = hashlib.sha256(json.dumps([package, steps[:-1], anchor], sort_keys=True).encode()).hexdigest()[:12]
        if rule['id'] == 'nav-' + identity:
            return 'navigation_reachability'
    return 'business'


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _selector(value):
    return (isinstance(value, dict) and len(value) == 1
            and next(iter(value)) in ATTR and _text(next(iter(value.values()))))


def _step_ok(op, value):
    if op in ASSERTIONS | {"require", "tap"}:
        return _selector(value)
    if op in {"restart", "back"}:
        return value is True
    if op == "scroll":
        return value in ("up", "down")
    if op == "input" and isinstance(value, dict) and _selector(value.get("selector")):
        if set(value) == {"selector", "value"}:
            return isinstance(value["value"], str) and bool(value["value"])
        if set(value) == {"selector", "env"}:
            return _text(value["env"]) and bool(VARIABLE.fullmatch(value["env"]))
    return False


def validate_rules(rules):
    """Validate all scenarios before starting any device interaction."""
    if not isinstance(rules, list):
        raise ValueError("rules must be an array")
    identifiers = set()
    for i, rule in enumerate(rules, start=1):
        if not isinstance(rule, dict) or set(rule) - {"id", "name", "steps", "timeout"}:
            raise ValueError(f"Invalid fields in rule #{i}")
        rid = rule.get("id")
        if not isinstance(rid, str) or not RULE_ID.fullmatch(rid) or rid in identifiers:
            raise ValueError(f"Rule #{i} requires a unique alphanumeric id, with optional . _ -")
        identifiers.add(rid)
        if not _text(rule.get("name")):
            raise ValueError(f"Rule {rid} requires a display name")
        timeout = rule.get("timeout", 5)
        if type(timeout) not in {float, int} or not 0 <= timeout <= 120:
            raise ValueError(f"Rule {rid} timeout must be between 0 and 120 seconds")
        steps = rule.get("steps")
        if not isinstance(steps, list) or not steps:
            raise ValueError(f"Rule {rid} requires at least one step")
        for pos, step in enumerate(steps, start=1):
            if not isinstance(step, dict) or len(step) != 1 or not _step_ok(*next(iter(step.items()))):
                raise ValueError(f"Invalid step {pos} in rule {rid}")
        if next(iter(steps[-1])) not in ASSERTIONS:
            raise ValueError(f"Rule {rid} must end with an expect or expect_absent assertion")
    return rules


def _no_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate key in rules JSON")
        result[key] = value
    return result


def load_rules(path):
    try:
        spec = json.loads(Path(path).read_text(encoding="utf-8-sig"),
                          object_pairs_hook=_no_duplicate_keys)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"Invalid rules JSON: {error}") from error
    if not isinstance(spec, dict) or set(spec) != {"rules"}:
        raise ValueError('Rules file must contain exactly one "rules" array')
    return validate_rules(spec["rules"])


class Blocked(Exception):
    """The environment or a precondition prevented a business judgment."""


class Mismatch(Exception):
    """A completed assertion observed a result contradicting the supplied rule."""


def _target_nodes(device, package):
    foreground = getattr(device, "foreground", None)
    if foreground is not None and foreground() != package:
        raise Blocked("前台应用与测试目标不符")
    xml = device.observe_home() if getattr(device,'observed_home',False) is True else device.source()
    nodes = [n for n in ET.fromstring(xml).iter()
             if n.get("package") and n.get("displayed") != "false"]
    if any(n.get("package") not in {package, "com.android.systemui"} for n in nodes):
        raise Blocked("外部应用、输入法或系统窗口覆盖页面")
    own = [n for n in nodes if n.get("package") == package]
    if not own:
        raise Blocked("尚未读到目标应用的可见界面节点")
    return own


def _target_description(selector):
    key, value = next(iter(selector.items()))
    return f"{ATTR[key]}={value!r}"


def _assertion_receipt(device, op, selector):
    hook=getattr(device,'assertion_receipt',None)
    if not callable(hook):
        return None  # Compatibility: no provenance is invented for legacy devices.
    receipt=hook(op,selector)
    if not isinstance(receipt,dict):
        raise Blocked('assertion_observation_receipt_missing')
    return receipt


def _wait(device, package, op, selector, timeout):
    kind, value = next(iter(selector.items()))
    attr = ATTR[kind]
    deadline = time.monotonic() + timeout
    while True:
        try:
            nodes = _target_nodes(device, package)
            # A blank/custom surface provides too little evidence for a missing label.
            if not any(n.get(attr, "").strip() for n in nodes):
                raise Blocked(f"当前页面未提供可判断的 {attr} 属性")
            matched = any(n.get(attr) == value for n in nodes)
            if op == "expect_absent":
                if not matched:
                    return _assertion_receipt(device,op,selector)
                reason = "等待结束时目标仍然可见"
            else:
                if matched:
                    return _assertion_receipt(device,op,selector)
                reason = "等待结束时未发现指定的可见节点"
            outcome = Blocked if op == "require" else Mismatch
        except Blocked as error:
            reason, outcome = str(error), Blocked
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise outcome(reason)
        time.sleep(min(.25, remaining))


def _describe_step(step):
    op, value = next(iter(step.items()))
    if op == "input":
        return "输入测试数据到 " + _target_description(value["selector"])
    if op in ASSERTIONS | {"require", "tap"}:
        label = {"require": "确认前置条件", "expect": "应显示", "expect_absent": "应消失", "tap": "点击"}[op]
        return label + " " + _target_description(value)
    if op == "scroll":
        return "滚动 " + value
    return {"restart": "保留数据并重启应用", "back": "返回上一页"}[op]


class InterruptedAttempt(KeyboardInterrupt):
    def __init__(self, record):
        self.record = record


def _attempt(device, package, rule, number, evidence):
    record = {"attempt": number, "status": "passed", "step": 0, "steps": [], "evidence": []}
    has_input = False
    for step in rule["steps"]:
        input_spec = step.get("input", {})
        if "env" in input_spec and not os.environ.get(input_spec["env"]):
            return dict(record, status="blocked", actual="测试输入的环境变量未设置")
    try:
        if getattr(device,'observed_home',False) is True:
            record["steps"].append("核对当前首页（未重启）")
            # _target_nodes validates the home anchor in the assertion
            # snapshot (also on polls), not in a separate pre-read.
        else:
            record["steps"].append("保留数据并重启应用")
            device.restart()
        for pos, step in enumerate(rule["steps"], start=1):
            op, value = next(iter(step.items()))
            record.update(step=pos, operation=op)
            record["steps"].append(_describe_step(step))
            if op in ASSERTIONS | {"require"}:
                receipt=_wait(device, package, op, value, rule.get("timeout", 5))
                if isinstance(receipt,dict):
                    record.setdefault('assertions',[]).append(dict(step=pos,receipt=receipt))
            elif op == "input":
                has_input = True
                data = os.environ[value["env"]] if "env" in value else value["value"]
                device.input(value["selector"], data)
            elif op == "tap":
                receipt=device.tap(value)
                if isinstance(receipt,dict):
                    record.setdefault('actions',[]).append(dict(step=pos,receipt=receipt))
            elif op == "scroll":
                device.scroll(value)
                reader = getattr(device, 'scroll_receipt', None)
                if callable(reader):
                    receipt = reader(value)
                    if not isinstance(receipt, dict):
                        raise Blocked('scroll_action_receipt_missing')
                    record.setdefault('actions', []).append(dict(step=pos,receipt=receipt))
            elif op == "back":
                action = getattr(device, 'rule_back', None)
                if callable(action):
                    receipt = action()
                    if not isinstance(receipt, dict):
                        raise Blocked('back_action_receipt_missing')
                    record.setdefault('navigation_actions', []).append(dict(step=pos,receipt=receipt))
                else:
                    device.back()
            else:
                getattr(device, op)()
    except Mismatch as error:
        record.update(status="failed", actual=str(error), expected=record["steps"][-1])
        if evidence and not has_input:
            try:
                record["evidence"] = list(evidence(f"{rule['id']}-step{record['step']}-run{number}") or [])
            except Exception as capture_error:
                record["evidence_note"] = f"现场保存失败 ({type(capture_error).__name__})"
            except KeyboardInterrupt:
                record['evidence_note'] = '现场保存中断 (KeyboardInterrupt)'
                record['interrupted'] = True
                raise InterruptedAttempt(record)
        elif has_input:
            record["evidence_note"] = "本次已输入测试数据，仅记录操作轨迹"
    except Blocked as error:
        record.update(status="blocked", actual=str(error))
    except Exception as error:
        # Driver exception messages may include entered values or full page contents.
        record.update(status="blocked", actual=f"操作或设备读取未完成 ({type(error).__name__})")
    return record


def run_rules(device, package, rules, *, repeats=1, evidence=None, progress=None):
    """Restart by default; an explicit observed-home task checks the current page instead."""
    validate_rules(rules)
    if type(repeats) is not int or not 1 <= repeats <= 20:
        raise ValueError("repeats must be an integer from 1 to 20")
    coverage, issues = [], []
    for rule in rules:
        attempts = []
        interrupted = None
        for i in range(1, repeats + 1):
            try:
                # Only the live loop knows the dispatch ordinal. Never infer it
                # from array position while rebuilding an archived report.
                observation = _attempt(device, package, rule, i, evidence)
                attempts.append({"attempt": i, **observation})
            except KeyboardInterrupt as error:
                attempts.append(error.record if isinstance(error, InterruptedAttempt) else
                                dict(attempt=i, status='unknown', step=0, steps=[], evidence=[],
                                     interrupted=True, actual='interrupted_attempt_outcome_unknown'))
                interrupted = error
                break
        statuses = {a["status"] for a in attempts}
        coverage.append({"rule_id": rule["id"], "name": rule["name"],
                         "rule_hash": hashlib.sha256(json.dumps(rule, sort_keys=True, ensure_ascii=False,
                                                               separators=(',', ':')).encode()).hexdigest(),
                         "assertion_kind": rule_kind(rule, package), "planned_attempts": repeats,
                         "status": next(iter(statuses)) if len(statuses) == 1 else "mixed",
                         "attempts": attempts})
        failed_steps = sorted({a["step"] for a in attempts if a["status"] == "failed"})
        for pos in failed_steps:
            failed = [a for a in attempts if a["status"] == "failed" and a["step"] == pos]
            first = failed[0]
            # Runs blocked at an earlier step are not observations of this assertion.
            observed = sum(a["step"] > pos or (a["step"] == pos and a["status"] != "blocked")
                           for a in attempts)
            issues.append({"id": f"rule:{rule['id']}:{pos}", "rule_id": rule["id"],
                           "kind": "business_assertion", "title": rule["name"] + " · " + first["expected"],
                           "expected": first["expected"], "actual": first["actual"],
                           "steps": first["steps"], "attempts": len(attempts), "planned_attempts": repeats,
                           "failures": len(failed),
                           "observed": observed, "severity": "待评估",
                           "evidence": [p for a in failed for p in a["evidence"]]})
        if progress:
            progress({"coverage": coverage, "issues": issues})
        if interrupted is not None:
            raise interrupted
    return {"coverage": coverage, "issues": issues}
