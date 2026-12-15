"""Bounded black-box navigation of an installed Android app's accessible UI."""

from collections import Counter, deque
from dataclasses import dataclass, field
from hashlib import sha256
import json
import re
import xml.etree.ElementTree as ET


# Automatic taps are opt-in by recognizable navigation labels. Business actions
# with side effects belong in explicit test rules with suitable fixture data.
_NAV = set("""
home library catalog catalogue categories category browse discover explore details detail
settings help about search results overview list menu tabs contents guide documentation
preferences bookshelf favorites favourites history information info profile more back
首页 主页 书架 书库 目录 分类 浏览 发现 探索 详情 详细信息 设置 帮助 关于 搜索 搜索结果
概览 列表 菜单 章节目录 指南 文档 偏好设置 收藏夹 历史记录 信息 个人资料 更多 返回
""".split()) | {"book details", "view details", "book list", "book shelf", "my library",
                "table of contents", "search results", "more info", "查看详情", "图书详情"}
_RISK = re.compile(
    r"登录|登陆|注册|退出|注销|密码|验证码|授权|允许|同意|确认|支付|付款|购买|结算|下单|转账|"
    r"删除|清除|清空|移除|取消|提交|上传|发送|分享|发布|拨打|充值|订阅|添加|加入|保存|绑定|"
    r"ログイン|購入|決済|削除|送信|共有|保存|許可|결제|구매|삭제|전송|로그인|허용|"
    r"(?i:\b(?:payer|acheter|supprimer|envoyer|autoriser|pagar|comprar|eliminar|enviar|"
    r"borrar|permitir|kaufen|bezahlen|löschen|senden|удалить|купить|оплатить|отправить)\b)|"
    r"(?i:\b(?:log\s?(?:in|out)|sign\s?(?:in|up|out)|register|pay(?:ment)?|checkout|"
    r"purchase|buy|order|transfer|delete|remove|erase|clear|send|share|post|submit|"
    r"upload|call|subscribe|confirm|continue|allow|accept|agree|grant|save|add|"
    r"reset|password|pin|verify|unlink|bind|cancel)\b)"
)
_SYSTEM_BARS = {"com.android.systemui"}
_PERMISSION_PACKAGES = {"com.android.permissioncontroller", "com.google.android.permissioncontroller",
                        "com.android.packageinstaller", "com.google.android.packageinstaller"}
_FIELDS = (("id", "resource-id"), ("desc", "content-desc"), ("text", "text"))
_UI_LABELS = _NAV | {"home page", "book", "my books", "empty shelf", "all books",
                      "no results", "no items", "empty list", "welcome", "search books",
                      "我的书架", "空书架", "书籍", "书籍详情", "空列表", "暂无结果", "全部图书"}
_PERSONAL = re.compile(r"(?i:account|user|person|profile|phone|email|address|password|"
                       r"contact|avatar|author|message|nickname|recipient|customer)|"
                       r"账户|账号|用户|姓名|手机|邮箱|收件人|地址|昵称|联系人|密码")


@dataclass
class Entry:
    label: str
    step: dict
    reason: str = ""
    leaf_action_label: str = ""
    leaf_action_selector: dict | None = None


@dataclass
class Screen:
    key: str
    title: str
    entries: list
    barrier: str = ""
    fault: str = ""
    dialog: str = ""
    attribution: str = ""
    exit_detail: str = ""
    anchors: tuple = ()
    label_values: frozenset = frozenset()
    replayable: set = field(default_factory=set)
    dialog_mentions_target: bool = False


def _words(value):
    value = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", value)
    return re.sub(r"[_./:-]+", " ", value).casefold().strip()


def _ui_label(value):
    return _words(value) in _UI_LABELS


def _anchors(nodes, parents):
    """Limit exported assertions to UI vocabulary or deliberate page titles."""
    labels, possible = set(), []
    for n in nodes:
        ancestors = [n]
        while ancestors[-1] in parents:
            ancestors.append(parents[ancestors[-1]])
        ids = " ".join(a.get("resource-id", "").rsplit("/", 1)[-1] for a in ancestors)
        sensitive = (_PERSONAL.search(ids) or any(a.get("password") == "true" or
                     "EditText" in a.get("class", "") for a in ancestors))
        rid = _words(n.get("resource-id", "").rsplit("/", 1)[-1])
        heading = (rid in {"page title", "screen title", "toolbar title", "section header",
                           "action bar title", "screen heading"} or n.get("role") == "heading")
        for key, attr in (("text", "text"), ("desc", "content-desc")):
            value = n.get(attr, "")
            if value:
                labels.add(value)
            if (sensitive or not 1 < len(value) <= 48 or value != value.strip()
                    or not all(ch.isalpha() or ch in " -·" for ch in value)):
                continue
            if _ui_label(value) or heading:
                # Prefer navigation vocabulary and nonclickable labels.
                possible.append((not _ui_label(value), n.get("clickable") == "true",
                                 key != "text", key, value))
    return tuple((key, value) for _, _, _, key, value in sorted(possible)), frozenset(labels)


def _navigation_structure(node, kids, parents):
    """Recognize tabs and detail links using role, containment and row contents."""
    role = (node.get("role") or node.get("roleDescription") or "").casefold()
    if role in {"tab", "tab item", "标签页", "onglet", "pestaña"}:
        return True
    lineage = []
    parent = node
    for _ in range(4):
        parent = parents.get(parent)
        if parent is None:
            break
        lineage.append(parent.get("class", "").split(".")[-1].lower())
    if any(c in {"tablayout", "tabwidget", "tabrow", "bottomnavigationview",
                 "navigationbarview", "navigationrailview"} for c in lineage):
        return True
    identifiers = [_words(n.get("resource-id", "").rsplit("/", 1)[-1]) for n in kids]
    if re.fullmatch(r"(?:tab|nav) (?:item |destination )?\w+(?: \w+)*", identifiers[0]):
        return True
    has_chevron = any(n.get("text", "") in {"›", "❯", "»", "→"} or n.get("content-desc", "") in
                      {"›", "❯", "»", "→"} for n in kids) or any(
        ident in {"chevron", "chevron right", "ic chevron right", "disclosure", "row arrow",
                  "arrow right", "ic arrow right", "ic arrow forward"} for ident in identifiers)
    if has_chevron and len(kids) > 1:
        return True
    in_list = any(c in {"recyclerview", "listview", "gridview", "lazycolumn", "lazyverticalgrid"}
                  for c in lineage)
    return in_list and any(re.fullmatch(r"(?:(?:tv|txt) )?(?:article|book|product|story|"
                                        r"movie|video|album|chapter|category) (?:title|name)", ident)
                           for ident in identifiers)


def _screen(xml, package, *, preferred_entry=None):
    root = ET.fromstring(xml)
    visible = []
    parents = {}
    def visit(el):
        if el.get("displayed") == "false":
            return
        visible.append(el)
        for child in el:
            parents[child] = el
            visit(child)
    visit(root)
    owned = [n for n in visible if n.get("package") == package]
    foreign = {n.get("package") for n in visible if n.get("package")} - {package}
    android_ids = {n.get("resource-id", "") for n in visible if n.get("package") == "android"}
    # Match platform issue-dialog buttons. Similar wording inside an app is
    # ordinary app content, not a platform signal.
    if android_ids & {"android:id/aerr_close", "android:id/aerr_wait"}:
        fault = "ANR" if "android:id/aerr_wait" in android_ids else "app_error"
        description = [n.get("text", "") for n in visible if n.get("package") == "android"
                       and n.get("resource-id") in {"android:id/alertTitle", "android:id/message",
                                                    "android:id/aerr_message"} and n.get("text")]
        mentions_target = re.search(r"(?<![\w.])" + re.escape(package) + r"(?![\w.])",
                                    " ".join(description))
        attribution = "系统异常消息含目标包名" if mentions_target else "系统异常涉及的应用归属待核实"
        dialog = sha256(json.dumps(description, ensure_ascii=False).encode()).hexdigest() if description else ""
        return Screen("", "Android 系统异常对话框", [], "系统显示应用异常对话框", fault,
                      dialog, attribution, dialog_mentions_target=bool(mentions_target))
    if foreign & _PERMISSION_PACKAGES:
        return Screen("", "系统权限对话框", [], "系统权限或安装确认需要测试人员处理")
    if not owned or foreign - _SYSTEM_BARS:
        return Screen("", "界面归属待核对", [], "界面树没有目标包或有其他应用窗口")
    counts = {key: Counter(n.get(attr) for n in owned if n.get(attr))
              for key, attr in _FIELDS}
    entries = []
    # Include text and selectable state: tabs with the same chrome can still
    # expose different outcomes. Ignore geometry, status bar clocks and focus.
    structure = [
        tuple(n.get(a, "") for a in ("class", "resource-id", "text", "content-desc",
                                      "clickable", "enabled", "checked", "selected", "scrollable"))
        for n in owned
    ]
    signature = sha256(json.dumps(structure, ensure_ascii=False).encode()).hexdigest()[:16]
    titles = [n.get("text") or n.get("content-desc") for n in owned
              if (n.get("text") or n.get("content-desc")) and n.get("password") != "true"]
    owned_set = set(owned)
    for node in owned:
        if node.get("clickable") != "true":
            continue
        kids = [n for n in node.iter() if n in owned_set]
        descendant_labels = list(dict.fromkeys(v for n in kids for attr in ("text", "content-desc")
                                              if (v := n.get(attr, "").strip())))
        rid = node.get("resource-id", "")
        label = (descendant_labels or [rid or node.get("class") or "无标识入口"])[0]
        selectors = [{key: node.get(attr)} for key, attr in _FIELDS
                     if counts[key][node.get(attr)] == 1]
        selector = selectors[0] if selectors else None
        # Only rank unique aliases on this very node, before dispatch.
        # Keep every label and id for the independent risk checks below.
        if preferred_entry is not None and len(selectors) > 1:
            selector = next((s for s in selectors if preferred_entry({"tap": s})), selector)
        if not selector:
            selector = next(({key: n.get(attr)} for n in kids[1:] for key, attr in _FIELDS[1:]
                             if counts[key][n.get(attr)] == 1), None)
        reason = ""
        identifier = _words(rid.rsplit("/", 1)[-1])
        if node.get("enabled") == "false":
            reason = "控件已禁用"
        elif any(n.get("password") == "true" for n in kids) or _RISK.search(" ".join(
            [_words(n.get("resource-id", "").rsplit("/", 1)[-1]) for n in kids] +
            [_words(s) for s in descendant_labels]
        )):
            reason = "登录、权限或可能改变业务数据的入口"
        elif ((root.get("source")=="flat-package-element-projection" and node.get("checkable")!="false")
              or any(n.get("checkable") == "true" or
                 any(k in n.get("class", "") for k in ("Switch", "EditText", "CheckBox", "ToggleButton"))
                 for n in kids)):
            reason = "需要明确输入或改变选项的业务用例"
        elif any(n is not node and n.get("clickable") == "true" for n in kids):
            reason = "容器内有独立控件，分别检查子入口"
        elif not selector:
            reason = "缺少唯一可见的控件标识"
        elif not (any(_words(v) in _NAV for v in descendant_labels or [identifier])
                  or _navigation_structure(node, kids, parents)):
            reason = "入口用途待确认，需配置业务用例"
        raw_labels = {v for attr in ("text", "content-desc") if (v := node.get(attr, ""))}
        risk_free_id = not _RISK.search(identifier) or all(
            matched.group().casefold() in _words(label) for matched in _RISK.finditer(identifier))
        leaf_label = ""
        if (selector and len(node) == 0 and len(raw_labels) == 1 and node.get("enabled") != "false"
                and node.get("password") != "true" and node.get("checkable") != "true"
                and not any(k in node.get("class", "") for k in ("Switch", "EditText", "CheckBox", "Toggle"))
                and risk_free_id):
            leaf_label = next(iter(raw_labels))
        stable_label = next(({key: leaf_label} for key, attr in (("text", "text"), ("desc", "content-desc"))
                             if leaf_label and node.get(attr) == leaf_label and counts[key][leaf_label] == 1), None)
        entries.append(Entry(label, {"tap": selector} if selector else {}, reason,
                             leaf_label if stable_label else "", stable_label))
    if any(n.get("scrollable") == "true" and n.get("enabled") != "false" for n in owned):
        entries.append(Entry("向下滚动", {"scroll": "down"}))
    anchors, labels = _anchors(owned, parents)
    replayable = {json.dumps(e.step, sort_keys=True) for e in entries if not e.reason and
                  (e.step.get("scroll") or "id" in e.step.get("tap", {}) or
                   any(_ui_label(v) for v in e.step.get("tap", {}).values()))}
    return Screen(signature, (titles or [package])[0], entries, anchors=anchors,
                  label_values=labels, replayable=replayable)


def explore(device, package, *, max_pages=12, max_depth=3, max_actions=40, evidence=None, page_event=None,
            dispatches=None, partial=None, unstarted=None, checkpoint=None):
    """Map visible actions. max_actions counts new action attempts; restoration
    uses bounded, validated replays of paths no longer than max_depth. An optional
    evidence(name, xml) callback captures the current device while it is unchanged.
    """
    if any(type(v) is not int for v in (max_pages, max_depth, max_actions)):
        raise ValueError("exploration limits must be integers")
    if max_pages < 1 or min(max_depth, max_actions) < 0:
        raise ValueError("expected max_pages >= 1 and nonnegative depth and actions")
    pages, coverage, issues = [], [], []
    if partial is not None:
        partial.update(pages=pages, coverage=coverage, issues=issues)
    known = {}
    queue = deque()
    actions = navigation = 0
    current = ""
    root_key = ""
    first_destination = None
    returned = False
    operations = [] if dispatches is None else dispatches

    def dispatch(step, source, send, pending=None):
        nonlocal navigation
        navigation += 1
        if pending is not None:
            pending.update(status="blocked", dispatch_state="unknown", reason="请求已派发，结果未知")
        if page_event:
            op = dict(number=navigation, step=step, last_observed_page=source, receipt="unknown",
                      subsequently_observed_page=None, transition_cause="unproven")
            operations.append(op)
        reply = send()
        if page_event:
            op["receipt"] = "acknowledged"
        if pending is not None:
            pending.update(dispatch_state="acknowledged", reason="操作获确认，目的页待观察")
        return reply

    def note_page(key):
        if page_event and operations and operations[-1]["receipt"] == "acknowledged":
            operations[-1]["subsequently_observed_page"] = key or None

    def record(page, label, path, status, reason, **extra):
        coverage.append(dict(page=page, label=label, path=path, status=status, reason=reason, **extra))

    def perform(step, source=None, observations=None, pending=None):
        nonlocal navigation
        if page_event and "tap" in step:
            guarded = getattr(device, "tap_observed", None)
            if guarded is None:
                raise RuntimeError("navigation_dispatch_source_unverified")
            session = device.session_fingerprint()
            def verify(xml):
                live = _screen(xml, package)
                if observations is not None:
                    observations["last_observed_page"] = live.key or None
                if (live.barrier or not live.key or live.key != source or
                        sum(e.step == step and not e.reason for e in live.entries) != 1):
                    raise RuntimeError("navigation_source_or_entry_changed")
            verify(device.source())
            guarded(step["tap"], verify, session, lambda send: dispatch(step, source, send, pending))
            return session
        if "scroll" in step and pending is not None and hasattr(device, "scroll_dispatched"):
            device.scroll_dispatched(step["scroll"], lambda send: dispatch(step, source, send, pending))
            return
        if page_event and "scroll" in step:
            device.scroll(step["scroll"], dispatch=lambda send: dispatch(step, source, send, pending))
            return
        if pending is not None and "tap" in step and hasattr(device, "tap_dispatched"):
            device.tap_dispatched(step["tap"], lambda send: dispatch(step, source, send, pending))
            return
        navigation += 1
        if pending is not None:
            pending.update(status="blocked", dispatch_state="unknown", reason="适配器调用中，派发未证")
        reply = _perform(device, step)
        if pending is not None:
            pending.update(dispatch_state="acknowledged", reason="操作获确认，目的页待观察")
        if observed and observations is not None and isinstance(reply, dict):
            observations['action_receipt'] = reply

    def report_fault(screen, xml, path):
        event = _issue_record(screen, package, path)
        issues.append(event)
        _capture(event, event["id"], evidence, xml, package)

    def add_page(screen, path, trail):
        pages.append(dict(id=screen.key, title=screen.title, path=path))
        if observed:
            trace = getattr(getattr(device, 'observer', None), 'trace', None)
            if trace is not None and trace.scope and trace.last is not None:
                # This is the source() consumed by _screen, not the adapter's
                # earlier, immediate post-click snapshot.
                event = trace.last
                event['exploration_page'] = screen.key
                pages[-1].update(observation=event['seq'], fingerprint=event['page'])
        known[screen.key] = screen
        if observed and not screen.entries:
            # This leaf is known before Back, even if its observation fails.
            record(screen.key, screen.title, path, "blocked", "未暴露可操作的无障碍入口")
            return
        queue.append((screen, path, trail))
        if unstarted is not None:
            for e in screen.entries:
                unstarted[id(e)] = dict(page=screen.key, label=e.label,
                    path=path + ([e.step] if e.step else []), status="skipped", reason="中断时尚未操作")

    def restore(trail):
        nonlocal navigation, current
        if current == (trail[-1][1] if trail else root_key):
            return
        current = ""
        dispatch({"restart":True}, None, device.restart)
        at = _screen(device.source(), package)
        note_page(at.key)
        if at.key != root_key:
            raise RuntimeError("重启后的首页已变化或被遮挡")
        for step, dest in trail:
            # Do not replay a tap if the safety classification changed.
            if not any(e.step == step and not e.reason for e in at.entries):
                raise RuntimeError("复测路径中的入口不可安全定位")
            session = perform(step, at.key)
            at = _screen(device.source(), package)
            if at.key != dest or (session and device.session_fingerprint() != session):
                raise RuntimeError("复测路径上的中间页面已变化")
            note_page(at.key)
        current = at.key

    def result():
        # A generated anchor must distinguish this page from every other observed
        # page. Filter again after exploration so late-discovered pages count too.
        frequency = Counter(label for page in known.values() for label in page.label_values)
        suggested = []
        for record in pages:
            screen = known[record["id"]]
            path = record["path"]
            if not path or json.dumps(path, sort_keys=True) not in approved_paths:
                continue
            anchor = next(({k: v} for k, v in screen.anchors if frequency[v] == 1), None)
            if anchor is None:
                continue
            fingerprint = json.dumps([package, path, anchor], sort_keys=True).encode()
            rule_id = "nav-" + sha256(fingerprint).hexdigest()[:12]
            suggested.append(dict(id=rule_id, name="导航检查 · " + next(iter(anchor.values())),
                                  steps=[*path, {"expect": anchor}]))
        return dict(pages=pages, coverage=coverage, issues=issues, suggested_rules=suggested,
                    limits=dict(max_pages=max_pages, max_depth=max_depth, max_actions=max_actions),
                    summary=dict(pages=len(pages), actions=actions, navigation_operations=navigation,
                                 statuses=dict(Counter(c["status"] for c in coverage))))

    approved_paths = {json.dumps([], sort_keys=True)}
    observed=getattr(device,'observed_home',False) is True
    try:
        if observed:
            xml=device.observe_home()
            first=_screen(xml,package,preferred_entry=device.observed_entry)
        else:
            first, xml = _observe(device, package, lambda: dispatch({"restart":True}, None, device.restart))
            note_page(first.key)
        if first.barrier:
            if first.fault:
                report_fault(first, xml, [])
            record("", first.title, [], "failed" if first.fault else "blocked", first.barrier)
            return result()
    except Exception as exc:
        if observed:raise
        record("", "启动目标应用", [], "blocked", str(exc))
        return result()
    root_key = current = first.key
    add_page(first, [], [])
    if page_event:
        page_event("home", navigation, None, first.key, {"restart": True}, xml, [])
    while queue:
        page, path, trail = queue.popleft()
        if not page.entries:
            record(page.key, page.title, path, "blocked", "未暴露可操作的无障碍入口")
        for entry in page.entries:
            next_path = path + [entry.step] if entry.step else path
            def add(status, reason, **extra):
                if entry.leaf_action_label:
                    extra["leaf_action_label"] = entry.leaf_action_label
                    extra["leaf_action_selector"] = entry.leaf_action_selector
                record(page.key, entry.label, next_path, status, reason, **extra)
                if unstarted is not None: unstarted.pop(id(entry), None)
            if entry.reason:
                add("blocked", entry.reason)
                continue
            if observed and not device.observed_entry(entry.step):
                add("blocked", "入口不在本轮导航范围")
                continue
            if len(path) >= max_depth or actions >= max_actions:
                add("skipped", "达到探索深度上限" if len(path) >= max_depth else "达到操作次数上限")
                continue
            actions += 1
            try:
                restore(trail)
            except Exception as exc:
                add("blocked", "无法恢复入口页面：" + str(exc))
                continue
            current = ""
            before_key = None
            capture_session = None
            receipt = {}
            pending = unstarted.get(id(entry)) if unstarted is not None else None
            if pending is not None:
                pending.update(dispatch_state="not_sent", reason="操作尚未派发")
            def observed_action():
                nonlocal before_key, capture_session
                capture_session = perform(entry.step, page.key, receipt, pending)
                if capture_session:
                    before_key = page.key
            try:
                dest, xml = _observe(device, package, observed_action)
            except Exception as exc:
                add("blocked", "操作或读取界面失败：" + str(exc), **receipt)
                continue
            if not observed:
                receipt = {}  # last_observed_page only belongs on blocked lookups
            if dest.barrier:
                if dest.fault:
                    report_fault(dest, xml, next_path)
                add("failed" if dest.fault else "blocked", dest.barrier, **receipt)
                continue
            current = dest.key
            if before_key and device.session_fingerprint() != capture_session:
                page_event("observation", navigation, None, dest.key, {}, xml, None)
                add("blocked", "导航观察跨越会话，结果未验证")
                current = ""
                continue
            note_page(dest.key)
            if dest.key == page.key:
                add("same_page", "操作后可访问界面没有变化", target=dest.key, **receipt)
            elif dest.key in known:
                add("explored", "动作确认后观察到已发现页面；变化原因未证" if page_event else "到达已发现页面", target=dest.key)
            elif len(pages) >= max_pages:
                add("skipped", "已到达新页面，达到页面数量上限，未深入枚举")
            else:
                if (json.dumps(path, sort_keys=True) in approved_paths and
                        json.dumps(entry.step, sort_keys=True) in page.replayable):
                    approved_paths.add(json.dumps(next_path, sort_keys=True))
                add("explored", "动作确认后观察到新页面；变化原因未证" if page_event else "到达新页面",
                    target=dest.key, **receipt)
                reached = coverage[-1]
                add_page(dest, next_path, trail + [(entry.step, dest.key)])
                if observed:
                    navigation += 1
                    if checkpoint is not None:
                        checkpoint(result())
                    try:
                        reached['return_observation']=device.observed_return()
                    except Exception as error:
                        from .driver_errors import public_action_reason
                        reached['return_observation']={'home_observed':None,'error':public_action_reason(error)}
            if page_event and before_key and dest.key != before_key:
                if first_destination is None:
                    first_destination = dest.key
                    page_event("different_page_observed", navigation, before_key, dest.key, entry.step, xml, next_path)
                elif not returned and dest.key == root_key:
                    returned = True
                    page_event("home_observed_again", navigation, before_key, dest.key, entry.step, xml, next_path)
    return result()


def _perform(device, step):
    if "tap" in step:
        return device.tap(step["tap"])
    else:
        device.scroll(step["scroll"])


def _exit_events(device):
    reader = getattr(device, "exit_events", None)
    if reader is None:
        return None
    try:
        events = reader()
        return {e["key"]: e for e in events if isinstance(e, dict) and e.get("key")
                and e.get("kind") in {"process_crash", "process_anr"}}
    except Exception:
        return None


def _observe(device, package, action, *, on_screen=None):
    """Observe exactly one transition. A new package-scoped exit can survive the UI."""
    before = _exit_events(device)
    xml = ""
    screen = None
    failure = None
    try:
        action()
        xml = device.source()
        screen = _screen(xml, package)
    except Exception as error:
        failure = error
    if screen is not None and on_screen is not None:
        on_screen(screen)
    after = _exit_events(device) if before is not None else None
    if before is not None and after is not None:
        for key, item in after.items():
            if key in before:
                continue
            detail = str(item.get("detail") or key)
            fault = "ANR" if item["kind"] == "process_anr" else "app_error"
            title = "目标包进程无响应" if fault == "ANR" else "目标包进程崩溃"
            return Screen("", title, [], title, fault, attribution=f"Android 记录了 {package} 的新进程退出事件",
                          exit_detail=detail), xml
    if failure is not None:
        raise failure
    return screen, xml


def _issue_record(screen, package, path):
    identifier = "UI-" + sha256(json.dumps([package, screen.fault, path], sort_keys=True).encode()).hexdigest()[:12]
    return dict(id=identifier, title=screen.title, severity="待评估", steps=path, path=path,
                expected="操作后目标应用可继续使用",
                actual=f"{screen.barrier} ({screen.fault})，{screen.attribution}"
                       + (" · " + screen.exit_detail if screen.exit_detail else ""),
                package=package, kind=screen.fault, dialog=screen.dialog, attribution=screen.attribution,
                signal="exit_history" if screen.exit_detail else "system_dialog",
                exit_detail=screen.exit_detail, attempts=1, failures=1, observed=1, occurrences=1, evidence=[])


def _capture(record, name, evidence, xml, package, on_observed=None):
    # System evidence (dialog identifiers or a process exit record) is available
    # even when Android's launcher or another application's UI is foreground.
    if evidence and xml:
        try:
            shown = {n.get("package") for n in ET.fromstring(xml).iter()
                     if n.get("displayed") != "false" and n.get("package")}
        except ET.ParseError:
            return
        if shown != {package}:
            record["evidence_note"] = "界面含系统或其他窗口，仅保留异常摘要"
            return
        try:
            capture = getattr(evidence, "capture", None)
            if on_observed is not None and callable(capture):
                def saved(paths):
                    record["evidence"] = paths
                    on_observed(record)
                record["evidence"] = capture(name, xml, on_saved=saved) or []
            else:
                record["evidence"] = evidence(name, xml) or []
        except Exception as exc:
            record["evidence_error"] = f"现场保存失败 ({type(exc).__name__})"


def _replay_attempt(device, package, issue, number, evidence, on_observed, replay_steps):
    path = issue["path"]
    step_index = 0
    matched = None
    parsed_dialog = None

    def reproduction(view):
        observed = _issue_record(view, package, path)
        return dict(status="reproduced", step=step_index, reason=view.attribution,
                    signal=observed["signal"], actual=observed["actual"], dialog=view.dialog,
                    exit_detail=view.exit_detail, evidence=[])

    def parsed(view):
        nonlocal matched, parsed_dialog
        if step_index == len(path) and view.dialog:
            parsed_dialog = dict(fingerprint=view.dialog, mentions_target=view.dialog_mentions_target,
                                 kind=view.fault)
        # Only the completed path and an independently attributable dialog
        # qualify before exit history. Never persist a system window's XML.
        if (step_index == len(path) and view.fault == issue["kind"]
                and view.dialog_mentions_target and view.dialog
                and (not issue.get("dialog") or issue["dialog"] == view.dialog)):
            matched = reproduction(view)
            matched["evidence_note"] = "界面含系统或其他窗口，仅保留异常摘要"
            on_observed(matched)

    try:
        screen, xml = _observe(device, package, device.restart, on_screen=parsed)
        for step_index, step in enumerate(path, start=1):
            if screen.barrier:
                return dict(status="blocked", step=step_index, reason="重现步骤前页面已被遮挡或异常")
            if not isinstance(step, dict) or not any(e.step == step and not e.reason for e in screen.entries):
                return dict(status="blocked", step=step_index, reason="当前页面缺少允许自动操作的对应入口")
            row = dict(attempt=number, position=step_index, action=step,
                       source_page=screen.key, dispatch_state="not_sent", observed_page=None)
            replay_steps.append(row)

            def dispatch(send):
                row["dispatch_state"] = "unknown"
                reply = send()
                row["dispatch_state"] = "acknowledged"
                return reply

            def act():
                kind = "tap" if "tap" in step else "scroll"
                guarded = getattr(device, kind + "_dispatched", None)
                if guarded is not None:
                    return guarded(step[kind], dispatch)
                row["dispatch_state"] = "unknown"
                _perform(device, step)
                row["dispatch_state"] = "adapter_completed"

            screen, xml = _observe(device, package, act, on_screen=parsed)
            row["observed_page"] = screen.key or None
    except Exception as exc:
        return dict(status="blocked", step=step_index, reason=f"重放操作未完成 ({type(exc).__name__})")

    if matched is not None:
        if screen.fault == issue["kind"] and screen.exit_detail:
            matched["exit_detail"] = screen.exit_detail
            matched["actual"] += " · " + screen.exit_detail
        return matched
    # An exit identifies the process, not a particular archived dialog.
    # Only parsed() can establish that match before the supplemental read.
    if issue.get("dialog") and screen.exit_detail:
        return dict(status="blocked", step=step_index, reason="未确认原弹窗，独立退出观察不计复现",
                    dialog_observation=parsed_dialog,
                    exit_observation=dict(signal="exit_history", kind=screen.fault,
                                          detail=screen.exit_detail, attempt=number, step=step_index))
    if screen.fault == issue["kind"]:
        if (issue.get("signal") == "exit_history" and not screen.exit_detail
                and not screen.dialog_mentions_target):
            return dict(status="blocked", step=step_index, reason="需核对系统异常与目标包进程的关联")
        if not screen.exit_detail and issue.get("dialog") and issue.get("dialog") != screen.dialog:
            return dict(status="blocked", step=step_index, reason="系统异常消息已改变，需核对是否同一问题")
        item = reproduction(screen)
        on_observed(item)
        _capture(item, f"{issue['id']}-run{number}", evidence, xml, package, on_observed)
        return item
    if screen.barrier:
        return dict(status="blocked", step=step_index, reason=screen.barrier)
    return dict(status="not_observed", step=step_index, reason="走完原路径，本轮未观察到记录的系统异常")


def replay_fault(device, package, issue, *, repeats=1, evidence=None, progress=None, replay_steps=None):
    """Replay only actions still permitted on the live screen of the same app."""
    if type(repeats) is not int or not 1 <= repeats <= 20:
        raise ValueError("repeats must be an integer from 1 to 20")
    if (not isinstance(issue, dict) or issue.get("kind") not in {"ANR", "app_error"}
            or not isinstance(issue.get("id"), str) or not re.fullmatch(r"UI-[0-9a-f]{12}", issue["id"])
            or issue.get("package") != package or not isinstance(issue.get("path"), list)):
        raise ValueError("Expected a recorded system fault for the selected package")
    attempts = []
    if replay_steps is None:
        replay_steps = []
    for n in range(1, repeats + 1):
        def on_observed(item):
            # The fault is known before optional evidence I/O can be interrupted.
            if progress is not None:
                progress(_fault_result(issue, [*attempts, dict(item, attempt=n)], repeats))

        attempts.append(dict(_replay_attempt(device, package, issue, n, evidence, on_observed, replay_steps), attempt=n))
        snapshot = _fault_result(issue, attempts, repeats)
        if progress is not None:
            progress(snapshot)
    return snapshot


def _fault_result(issue, attempts, repeats):
    counts = Counter(a["status"] for a in attempts)
    status = next(iter(counts)) if len(counts) == 1 else "mixed"
    observed = len(attempts) - counts["blocked"]
    row = dict(page="", label=issue.get("title", "系统异常复测"), path=issue["path"], status=status,
               attempts=list(attempts), reason=f"复现 {counts['reproduced']}/{observed} 次，受阻 {counts['blocked']} 次")
    reproduced = []
    if counts["reproduced"]:
        files = []
        for attempt in attempts:
            refs = attempt.get("evidence", [])
            files.extend(refs if isinstance(refs, list) else [refs])
        item = {key: issue[key] for key in ("id", "package", "kind", "path", "dialog", "title", "steps",
                                            "expected", "actual", "severity", "attribution", "signal",
                                            "exit_detail") if key in issue}
        current = next(a for a in reversed(attempts) if a["status"] == "reproduced")
        item.update(actual=current["actual"], dialog=current["dialog"], attribution=current["reason"],
                    exit_detail=current["exit_detail"], signal=current["signal"])
        item.update(attempts=len(attempts), observed=observed, failures=counts["reproduced"],
                    occurrences=counts["reproduced"], evidence=files)
        reproduced.append(item)
    return dict(pages=[], issues=reproduced, coverage=[row], limits={"repeats": repeats},
                summary=dict(attempts=len(attempts), statuses=dict(counts)))
