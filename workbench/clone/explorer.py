"""Offline observations and bounded read-only navigation for clone-v1.

The caller owns live selector revalidation, the device lease and proof capture.
Only the exact raw (from, key) pair may be joined to a frozen feature.
"""
from hashlib import sha256
import re
from time import monotonic
import xml.etree.ElementTree as ET

from workbench.blind import screen
from workbench.explore import _RISK, _words


# A navigation-looking child must not authorize its enclosing action or an
# existing clone. Ignore package prefixes when classifying Android view IDs.
_DENY = re.compile(
    r"分身|克隆|启动|运行|账号|账户|会员|支付|全局|系统设置|通知权限|私信|消息发送|"
    r"\b(?:clone|launch|run|account|vip|premium|billing|permission|global|system settings)\b", re.I)
_VOLATILE = re.compile(
    r"((?:倒计时|剩余|倒数|countdown|remaining)\s*[:：]?\s*)\d+(?=\s*(?:秒|s\b|seconds?\b))", re.I)


def _guard(root, package):
    """Compute extra vetoes for each original selector, including ancestors."""
    denied = {}

    def visit(node, inherited):
        if node.get("displayed") == "false":
            return False
        rid = _words(node.get("resource-id", "").rsplit("/", 1)[-1])
        labels = " ".join(map(_words, screen.label_of(node)))
        tokens = rid + " " + labels
        unsafe = bool(
            node.get("package") not in (None, "", package)
            or node.get("enabled") == "false"
            or node.get("long-clickable") == "true"
            or node.get("password") == "true" or node.get("checkable") == "true"
            or screen.MUTABLE.search(node.get("class", ""))
            or _DENY.search(tokens) or screen.AUTH.search(tokens)
            or screen.RISK.search(tokens) or _RISK.search(tokens))
        nested = [visit(child, inherited or unsafe) for child in node]
        risk = unsafe or any(nested)
        if node.get("package") == package and (risk or inherited):
            attrs = {k: node.get(k) for k in ("resource-id", "class", "text", "content-desc")
                     if node.get(k) and node.get("password") != "true"}
            denied[screen.signature(attrs)] = "控件或关联区域可能涉及写入、授权或既有分身"
        return risk

    visit(root, False)
    return denied


def inspect(xml: str, package: str, front: str) -> dict:
    """Preserve B-01 selectors. Normalize only explicitly volatile observations."""
    try:
        if not package or "<!DOCTYPE" in xml:
            raise ValueError
        raw = screen.interpret(xml, package, front)
        if raw.barrier:
            return dict(page=raw.page, state=raw.state, title=raw.title,
                        barrier=raw.barrier, entries=[], transports=[])
        tree = ET.fromstring(xml)
        denied = _guard(tree, package)
        view = raw
        if _VOLATILE.search(xml):
            for node in tree.iter():
                for attr in ("text", "content-desc"):
                    if node.get(attr):
                        node.set(attr, _VOLATILE.sub(r"\1#", node.get(attr)))
            view = screen.interpret(ET.tostring(tree, encoding="unicode"), package, front)
    except (ET.ParseError, ValueError, RecursionError, LookupError):
        return dict(page="", state="", title="", barrier="界面树无效", entries=[], transports=[])

    result = dict(page=view.page, state=view.state, title=view.title,
                  barrier=view.barrier, entries=[], transports=[])
    for choice in raw.choices:
        kind, key = choice["kind"], choice["key"]
        if kind == "back":
            continue
        reason = choice["reason"] or denied.get(screen.signature(choice["selector"]["attrs"]), "")
        item = {**choice, "from": raw.state, "reason": reason}
        if kind == "tap":
            digest = sha256(f"{view.state}|{key}|{kind}".encode()).hexdigest()
            result["entries"].append(dict(item, id="N" + digest[:16]))
        elif kind == "scroll":
            result["transports"].append(item)
    return result


def explore(start, move, *, max_depth=20, max_actions=240):
    """Depth-first traversal. Keep an inventory even when navigation stops.

    A scroll is the last branch of a viewport and has no inverse Back.
    No action is sent after an uncertain outcome or an unexpected return.
    """
    for value, cap in ((max_depth, 20), (max_actions, 240)):
        if type(value) is not int or not 0 <= value <= cap:
            raise ValueError("探索预算超出契约范围")
    deadline = monotonic() + 3600
    trace = dict(entries=[], events=[], actions=0, end="", depth=0)
    rows, visited = {}, set()
    current = start

    def inventory(view, path):
        trace["depth"] = max(trace["depth"], len(path))
        for item in view["entries"]:
            if item["kind"] != "tap" or item["id"] in rows:
                continue
            row = dict(item, module=view["title"], path=path + [item],
                       status="blocked", to="", reason=item["reason"] or view["barrier"])
            rows[item["id"]] = row
            trace["entries"].append(row)

    def dispatch(item, path):
        nonlocal current
        if trace["actions"] >= max_actions or monotonic() >= deadline:
            trace["end"] = "动作或时间预算耗尽"
            return None
        event = dict(entry=item, source=current["state"], target="", reason="")
        trace["actions"] += 1
        trace["events"].append(event)
        try:
            result = move(item)
            if not result["state"] and not result["barrier"]:
                raise ValueError
            inventory(result, path)
            current = result
            event.update(target=result["state"], reason=result["barrier"])
            if result["barrier"]:
                trace["end"] = result["barrier"]
        except Exception:
            # Driver exceptions can contain private addresses or session IDs.
            event["reason"] = trace["end"] = "动作结果未知，停止派发"
        return event

    def walk(path):
        source = current["state"]
        if source in visited or trace["end"]:
            return
        visited.add(source)
        for item in current["entries"] + current.get("transports", []):
            if trace["end"]:
                return
            kind = item["kind"]
            if kind not in ("tap", "scroll") or item["reason"]:
                continue
            row = rows[item["id"]] if kind == "tap" else None
            if len(path) >= max_depth:
                if row:
                    row["reason"] = "达到探索深度上限"
                continue
            fresh = current["entries"] if row else current.get("transports", [])
            if fresh.count(item) != 1:
                if row:
                    row["reason"] = "定位或安全条件已变化"
                continue
            event = dispatch(item, path + [item])
            if not event:
                return
            changed = event["target"] != source
            if not changed and not event["reason"]:
                event["reason"] = "未观察到状态变化"
            if row:
                row.update(to=event["target"], reason=event["reason"],
                           status="blocked" if event["reason"] else "observed")
            if trace["end"]:
                return
            if not changed:
                continue
            walk(path + [item])
            if trace["end"] or kind == "scroll":
                return
            if current["state"] != source:
                back = dispatch({"kind": "back"}, path)
                if not back or trace["end"]:
                    return
                if current["state"] != source:
                    back["reason"] = trace["end"] = "返回未恢复来源状态"
                    return

    inventory(start, [])
    trace["end"] = start["barrier"]
    walk([])
    for row in trace["entries"]:
        if row["status"] == "blocked" and not row["reason"]:
            row["reason"] = trace["end"] or "未安全到达该入口"
    trace["end"] = trace["end"] or "可用导航已遍历"
    return trace
