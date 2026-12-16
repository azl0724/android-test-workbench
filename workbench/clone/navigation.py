"""Phase-local entry evidence. The queue owns sessions, files and plan sealing.

No private text or selectors go into exported cases. The local replay program
contains only fingerprints. Business taps are receipts, never instructions.
"""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic

from ..blind.common import canonical, require, sha
from ..blind.screen import NAV
from . import explorer


CONTRACT = json.loads(Path(__file__).with_name("contract.json").read_bytes())
PKG = CONTRACT["target"]["package"]
LIMITS = CONTRACT["policy"]
LABELS = NAV | {"用户中心", "任务管理", "添加克隆", "添加分身", "创建分身", "应用选择",
                "选择应用", "删除分身", "登录", "支付", "发送", "搜索应用"}
BUSINESS = {"add": "添加克隆", "select": "选择测试应用", "create": "创建分身",
            "launch": "启动测试分身", "write": "写入测试标记", "restart": "重开分身",
            "cleanup": "清理本次分身", "search": "搜索测试应用", "option": "测试分身选项"}
REASONS = {
    "风险操作或涉及数据变更", "需输入或可能修改选项", "控件不可用", "上层控件有风险",
    "受阻 · 登录、验证码或授权", "用途不明，未证实为只读导航", "控件定位不唯一",
    "容器含多个控件，独立判断子项", "控件或关联区域可能涉及写入、授权或既有分身",
    "动作或时间预算耗尽", "动作结果未知，停止派发", "达到探索深度上限", "返回未恢复来源状态",
    "未安全到达该入口", "未观察到状态变化", "定位或安全条件已变化", "深度达到上限",
    "未观察到可验证的状态变化",
}


def _label(entry):
    value = entry.get("label", "").strip().lower()
    return value if value in LABELS else "点击入口（原文仅本机可见）"


def _step(entry):
    if entry["kind"] == "scroll":
        return "向下滚动"
    return _label(entry) + " · 控件 " + entry["key"][:12]


def _row(fid, entry, path, reason):
    return dict(id=fid, module="冻结入口" if fid.startswith("F") else "新增入口",
                label=_label(entry), precondition="工作台独占会话，从 Clone App 首页开始",
                steps=[_step(item) for item in path], expected="到达可辨明的不同状态，独立复测目标一致",
                runnable=False, status="blocked", reason=reason, first=None, replay=None)


def _observe(row, phase, session, before, after, target, expected, blocked=""):
    require(before["name"] != after["name"], "缺少独立前后帧")
    passed = not blocked and bool(target) and target == expected
    actual = blocked or ("实际到达状态 " + target)
    row[phase] = dict(session=session, before=before, after=after, actual=actual, passed=passed)
    if phase == "first":
        row.update(runnable=passed, reason=blocked or "首轮已观察，等待独立复测")
        if passed:
            row["expected"] = "复现首轮点击后的目标状态 " + expected
    elif blocked:
        row.update(status="blocked", reason=blocked)
    elif passed:
        row.update(status="verified", reason="")
    else:
        row.update(status="failed", reason="独立复测的目标状态与封存预期不符")


def _alias(phone):
    value = phone.details["session_alias"]
    require(isinstance(value, str) and value and phone.package == PKG, "目标或会话不符")
    return value


def _sample(capture):
    view, proof = capture()
    state = explorer.inspect(view.xml, PKG, view.front)
    return view, proof, state


def _move(phone, capture, session, step):
    """Re-resolve the live raw choice, including both policy layers, before I/O."""
    view, before, source = _sample(capture)
    require(_alias(phone) == session and view.front == phone.front() == PKG
            and not view.barrier and not source["barrier"]
            and source["state"] == step["source"], "来源或前台已变")
    if step["kind"] == "back":
        operation = "back"
    else:
        require(step["kind"] in ("scroll", "tap"), "非法导航动作")
        options = source["entries"] + source["transports"]
        live, = [e for e in options if e["key"] == step["key"] and e["kind"] == step["kind"]]
        require(not live["reason"] and (not step["raw"] or view.state == step["raw"]),
                "安全条件或冻结来源不符")
        operation, = [e for e in view.choices if e["kind"] == live["kind"]
                      and e["key"] == live["key"] and e["selector"] == live["selector"]
                      and not e["reason"]]
    phone.operate(operation, view)
    _, after, dest = _sample(capture)
    require(_alias(phone) == session, "采集期间会话变化")
    return dest, before, after


def _business(actions):
    seen = set()
    for action in actions or ():
        entry = action["entry"]
        if entry["kind"] != "tap":
            continue
        key = action["source"], entry["key"], action["op"]
        if not all(key) or key in seen:
            continue
        seen.add(key)
        yield key, action


def _signature(action, frozen):
    """Only the port can attest which fields are the run token and process ID.

    Never normalize a legacy F lookup. Its destination is still comparable
    across rounds when the port supplies a token-independent observation.
    """
    normal = action.get("normalized") if action["op"] in BUSINESS else None
    if not normal:
        return action["source"], action["entry"], action["target"], False
    entry = normal["entry"]
    require(entry.get("kind", "tap") == "tap" and entry.get("key") and
            normal["source"], "业务控件规范化结果不完整")
    source = action if frozen else normal
    target = normal["target"] if action["target"] else ""
    if action["target"] == action["source"] or target == normal["source"]:
        target = source["source"]
    return source["source"], dict(source["entry"], kind="tap"), target, True


def merge_actions(cases, plan, actions, session, *, baseline=None):
    """Join already performed lifecycle taps using exact keys, never by label.

    baseline maps (raw state, control key) to F IDs for discovery. On replay
    accept only exact observations in the saved program and never extend it.
    """
    if baseline is None:
        receipts = list(_business(actions))
        used = set()
        # An exact F receipt always has priority over a normalized N match.
        for step in sorted(plan["business"], key=lambda item: item["id"].startswith("N")):
            row = cases[step["id"]]
            matches = []
            for key, action in receipts:
                if key in used or action["op"] != step["op"]:
                    continue
                source, entry, target, normalized = _signature(action, step["id"].startswith("F"))
                if ((source, entry["key"]) == (step["source"], step["key"])
                        and normalized == step.get("normalized", False) and target):
                    matches.append((key, action, target))
            if len(matches) != 1:
                row["reason"] = "复测没有同一来源、控件与业务动作的有效回执"
                continue
            key, action, target = matches[0]
            used.add(key)
            _observe(row, "replay", session, action["before"], action["after"],
                     target, step["target"])
        return
    for (raw_source, raw_key, op), action in _business(actions):
        mapped = baseline.get((raw_source, raw_key), "")
        if mapped in cases and cases[mapped]["first"]:
            continue
        frozen = mapped.startswith("F")
        source, entry, target, normalized = _signature(action, frozen)
        key = entry["key"]
        fid = mapped if frozen or not normalized else ""
        fid = fid or "N" + sha256(f"{source}|{key}|tap".encode()).hexdigest()[:16]
        if mapped and mapped != fid and mapped in cases:
            # The explorer inventoried this exact unexecuted business control
            # before its port supplied a stable per-run-independent signature.
            del cases[mapped]
        if fid in cases and cases[fid]["first"]:
            continue
        row = _row(fid, entry, [entry], "待核对业务点击")
        row["label"] = BUSINESS.get(op, _label(entry))
        row["steps"] = ["按全链路到达业务步骤 · " + row["label"], _step(entry)]
        blocked = "" if target and target != source else "业务点击后未确认目标状态变化"
        _observe(row, "first", session, action["before"], action["after"], target, target, blocked)
        cases[fid] = row
        if not blocked:
            plan["business"].append(dict(id=fid, source=source, key=key, op=op,
                                         target=target, normalized=normalized))


def discover(phone, capture, baseline_rows, actions=None):
    """Run bounded safe exploration once, retaining all unmatched frozen rows."""
    session = _alias(phone)
    baseline, cases = {}, {}
    for row in baseline_rows:
        entry, fid = row["entry"], row["id"]
        pair = row["from"], entry["key"]
        require(entry["kind"] == "tap" and pair not in baseline and fid not in cases, "重复或无效基线")
        baseline[pair] = fid
        reason = "本轮未重现冻结来源状态与控件组合"
        if row.get("reason") in REASONS:
            reason += "。上次记录为“" + row["reason"] + "”"
        path = [p["entry"] for p in row.get("path", [])] or [entry]
        cases[fid] = _row(fid, entry, path, reason)
    plan = dict(session=session, events=[], business=[])
    observations = {}

    def feature(item):
        return baseline.get((item["from"], item["key"]), item["id"])

    _, _, current = _sample(capture)

    def move(item):
        nonlocal current
        kind = item["kind"]
        fid = feature(item) if kind == "tap" else ""
        step = dict(kind=kind, source=current["state"], key=item.get("key", ""),
                    raw=item["from"] if fid.startswith("F") else "", id=fid)
        current, before, after = _move(phone, capture, session, step)
        target = current["state"]
        if fid:
            observations[fid] = before, after, target
        if not current["barrier"] and target and target != step["source"]:
            plan["events"].append(dict(step, target=target))
        return current

    trace = explorer.explore(current, move, max_depth=LIMITS["max_depth"],
                             max_actions=LIMITS["max_actions"])
    for item in trace["entries"]:
        fid = feature(item)
        # A new entry may normalize a volatile counter in its state. Its raw
        # receipt must still bind to that same N ID, without adding another row.
        baseline.setdefault((item["from"], item["key"]), fid)
        reason = item["reason"] if item["reason"] in REASONS else "页面受阻或无法继续确认目标"
        row = _row(fid, item, item["path"], reason)
        if fid in observations:
            before, after, target = observations[fid]
            _observe(row, "first", session, before, after, target, target,
                     "" if item["status"] == "observed" else reason)
        cases[fid] = row
    merge_actions(cases, plan, actions, session, baseline=baseline)
    rows = list(cases.values())
    plan["sha256"] = sha(canonical([rows, plan]))
    return rows, plan


def replay(phone, capture, cases, plan, actions=None):
    """Replay the sealed trajectory only, without calling the explorer again."""
    session = _alias(phone)
    unsealed = {k: v for k, v in plan.items() if k != "sha256"}
    require(sha(canonical([cases, unsealed])) == plan["sha256"], "首轮用例或复测路径已变更")
    require(session != plan["session"] and len(plan["events"]) <= LIMITS["max_actions"],
            "非独立复测或动作超限")
    rows = {row["id"]: row for row in deepcopy(cases)}
    require(len(rows) == len(cases) and all(not row["replay"] and (
        not row["first"] or row["first"]["session"] == plan["session"]) for row in cases),
        "首轮会话或用例不一致")
    for row in rows.values():
        if row["runnable"]:
            row["reason"] = "复测路径中断，未到达该入口"
    merge_actions(rows, plan, actions, session)
    deadline = monotonic() + LIMITS["max_seconds"]
    for step in plan["events"]:
        row = rows[step["id"]] if step["kind"] == "tap" else None
        if monotonic() >= deadline:
            if row:
                row["reason"] = "复测时间预算耗尽"
            break
        try:
            dest, before, after = _move(phone, capture, session, step)
        except Exception:
            if row:
                row["reason"] = "复测来源、控件或动作回执无法安全确认，未重发"
            break
        if row:
            _observe(row, "replay", session, before, after, dest["state"], step["target"],
                     "复测目标页面受阻" if dest["barrier"] else "")
        if dest["barrier"] or dest["state"] != step["target"]:
            break
    return list(rows.values())
