"""Single-use paired Clone App 4.1.0 adapter. No standalone device entry point."""
from hashlib import sha256
import os
import re
from unicodedata import normalize
from urllib.parse import quote
import xml.etree.ElementTree as ET

from ..blind.device import RemoteError, W3C, xpath_value
from ..blind.screen import AUTH, interpret
from . import controls, picker_scan
from .lifecycle import Blocked, OPS
from .port import (ADD, HAZARD, HOST, LABEL, NAME, PROBE, Port, _fixture_identity, by_id, check, one,
                   picker, probe)

H = HOST + ':id/'
P = PROBE + ':id/'
DEFAULTS = (LABEL, LABEL + '(1)')


def _foreground_timeout(error, serial):
    # Match only the complete diagnostic from the bound driver. rpc() retains
    # 420 message characters. A diagnostic at that boundary may be truncated.
    if not isinstance(error, RemoteError) or not error.complete_unknown_error:
        return False
    adb = os.environ.get('AT01_ADB', '')
    if (not os.path.isabs(adb) or os.path.basename(adb) != 'adb'
            or not isinstance(serial, str) or not re.fullmatch(r'[a-zA-Z0-9._-]+(?::[0-9]+)?', serial)):
        return False
    # The driver formats its command from the SDK, while the host binding
    # uses AT01_ADB. Build the expected string from our own inputs only.
    sdk = os.environ.get('ANDROID_HOME', '')
    if (sdk != os.environ.get('ANDROID_SDK_ROOT', '')
            or (sdk and (not os.path.isabs(sdk) or os.path.normpath(sdk) != sdk))):
        return False
    # mac_start verifies both executables separately. They need not be the
    # same inode, and their paths are not interchangeable in diagnostics.
    executable = os.path.join(sdk, 'platform-tools', 'adb') if sdk else adb
    selector = serial.replace(':', r'\:')
    message = ("Could not retrieve the currently focused package and activity. "
               "Original error: Error executing adbExec. Original error: "
               f"'Command '{executable} -P 5037 -s {selector} shell dumpsys window displays' "
               "timed out after 20000ms'. Try to increase the 20000ms adb execution "
               "timeout represented by 'adbExecTimeout' capability")
    return len(message) < 420 and str(error) == '500 unknown error: ' + message


def _picker_reference(entry, scanned, inventory):
    # Only a separately attested, stable first-round viewport can authorize a read.
    if (isinstance(inventory, picker_scan._HeadedList)
            and picker_scan._shape(ET.fromstring(entry), set()) ==
            picker_scan._shape(ET.fromstring(scanned), set())):
        return scanned


def _check_window(raw):
    tree = ET.fromstring(raw)
    check(tree.tag == 'hierarchy' and all(
        n.get('package') in (None, '', HOST, PROBE) and n.get('password') != 'true'
        for n in tree.iter() if n.get('displayed') != 'false'), '外部窗口或密码提示')


def _window(tree):
    ids = {n.get('window-id') for n in tree.iter() if n is not tree}
    check(len(ids) == 1 and next(iter(ids)) and tree.tag == 'hierarchy'
          and tree.get('displayed') != 'false' and tree.get('package') in (None, '', HOST)
          and all(n.get('package') == HOST and n.get('displayed') == 'true'
                  for n in tree.iter() if n is not tree), '选择页窗口归属或可见性不明')
    return ids.pop()


# This phrase describes a read of installed apps, never an install action.
# Only the isolated, non-interactive status below the toolbar can use it.
_READING_INSTALLED = re.compile(
    r'(?:正在)?(?:加载|读取|扫描|查找|查询|检索|列出|初始化)(?:本机|手机上|设备上)?'
    r'已安装的?(?:应用程序|应用|软件)(?:列表)?(?:中)?(?:[, ]*请稍[候等])?[.。…]{0,6}')


def _picker_title(ns, prior):
    # The loading layout can size the title differently. Only its right edge
    # can move. Both variants must fit beside the same back icon in the bar.
    left, top, right, bottom = picker_scan._bounds(ns[7])
    bx, by, br, bb = picker_scan._bounds(ns[8])
    x, y, r, b = picker_scan._bounds(ns[9])
    x0, y0, r0, b0 = picker_scan._bounds(prior[9])
    check((x, y, b) == (x0, y0, b0) and left <= bx and br <= x
          and max(r, r0) <= right and top <= min(by, y) and max(bb, b) <= bottom,
          '选择页标题未在同一顶栏内或与返回图标重叠')


def _loading_picker(raw, reference):
    """Recognize only the non-interactive placeholder under the same picker toolbar."""
    view = interpret(raw, HOST, HOST)
    check(reference and not view.barrier and not view.notice, '缺少首轮选择页对照或存在风险')
    root, full = ET.fromstring(raw), ET.fromstring(reference)
    window = _window(root)
    _window(full)
    ns, prior = list(root.iter()), list(full.iter())

    def structure(tree):
        items = list(tree.iter())
        parent = {child: i for i, node in enumerate(items) for child in node}
        return [(parent[n], n.get('class')) for n in items[1:]]

    shape = [(i, 'android.widget.' + c) for i, c in (
        (0, 'FrameLayout'), (1, 'LinearLayout'), (2, 'FrameLayout'),
        (3, 'LinearLayout'), (4, 'FrameLayout'), (5, 'LinearLayout'),
        (6, 'LinearLayout'), (7, 'ImageView'), (7, 'TextView'),
        (6, 'LinearLayout'), (10, 'ImageView'), (10, 'TextView'))]
    check(structure(root) == shape and structure(full)[:9] == shape[:9]
          and all(a.tag == b.tag and all(a.get(k) == b.get(k) for k in
                  (*controls.FIELDS, 'enabled', 'clickable'))
                  for a, b in zip(ns[:10], prior[:10]))
          and all(a.get('bounds') == b.get('bounds') for a, b in zip(ns[:9], prior[:9])),
          '选择页标题栏或占位层级不符')
    back, title, label = ns[8], ns[9], ns[12]
    status = normalize('NFKC', label.get('text', ''))
    reading = (_READING_INSTALLED.fullmatch(status) is not None
               and (status.startswith('正在') or status.rstrip('.。').endswith(('中', '请稍等', '请稍候'))
                    or status.endswith(('..', '。。'))))
    if reading:
        _picker_title(ns, prior)
    else:
        check(title.get('bounds') == prior[9].get('bounds'), '缺少可核实的加载状态或标题范围不同')
    check(title.get('text') == '选择应用程序'
          and [n for n in ns if n.get('text')] == [title, label]
          and [n for n in ns if n.get('content-desc')] == [back]
          and [n for n in ns if n.get('clickable') == 'true'] == [back]
          and re.search(r'返回|向上导航|\b(?:back|navigate up)\b', controls._words(back), re.I)
          and label.get('text').strip() and label.get('text').isprintable(),
          '选择页标题、返回或占位标签不符')
    for i, n in enumerate(ns[1:], 1):
        words = normalize('NFKC', controls._words(n))
        if i > 9:
            identifier = normalize('NFKC', n.get('resource-id', '').rsplit('/', 1)[-1]).casefold()
            check(all(n.get(k, 'false') == 'false' for k in ('focusable', 'accessibility-focused'))
                  and not re.search(r'access|request|install|download|permission|grant|allow|accept|'
                                    r'click|button|confirm|retry|continue|dialog|popup|支付|下载|请求|许可',
                                    identifier), '加载提示可能需要交互')
        denied = controls.DENY.findall(words)
        check(n.tag in ('node', n.get('class')) and n.get('enabled') == 'true'
              and n.get('clickable') in ('true', 'false')
              and all(n.get(k, 'false') == 'false' for k in (
                  'password', 'long-clickable', 'scrollable', 'checkable', 'checked', 'editable',
                  'context-clickable', 'dismissable', 'text-entry-key', 'showing-hint',
                  'focused', 'selected', 'content-invalid', 'can-open-popup'))
              and not any(n.get(k) for k in ('hint', 'tooltip-text', 'state-description', 'error'))
              and n.get('resource-id') not in (ADD, NAME, H+'indexableLayout', H+'ll_his_list')
              and not any(rule.search(words) for rule in (AUTH, HAZARD, controls.DESTRUCTIVE))
              and (not denied or (n is label and reading and denied == ['安装']))
              and (i <= 9 or not re.search(r'点击|重试|返回|失败|错误|异常|打开|设置|没有可选|'
                                            r'\b(?:btn|button|retry|atw|error|continue|proceed)\b', words, re.I))
              and not re.search(r'确定|确认|取消|拒绝|警告|弹窗|对话框|隐私|协议|开启|继续|广告|'
                                r'\b(?:dialog|popup|overlay|alert|cancel|confirm|permission|ok|accept)\b',
                                words, re.I), '占位页存在其他提示或操作')
    return window


def _confirm_picker(raw, reference, window):
    tree = ET.fromstring(raw)
    check(_window(tree) == window and picker_scan._shape(tree, {'window-id'}) ==
          picker_scan._shape(ET.fromstring(reference), {'window-id'}), '复查选择页窗口或完整列表变化')


def _no_nested_retry():
    # Phone.observe calls retry_guard inside its transport exception handler.
    # Propagate the original error instead of starting another observation.
    raise


def _key(value):
    # Conflict detection only. All dispatch locators still use original text.
    return ' '.join(normalize('NFKC', value).casefold().split())


def check_available(names, token):
    check(not any(_key(s).startswith(_key(LABEL)) or _key(s) == _key(token)
                  for s in names), '已有同名或近似测试分身')


def _consistent(nodes, name, existing):
    # A card can expose an accessibility label independent of its text.
    # Never let a matching title override a contradictory name or package.
    others = {_key(x) for x in existing if x != name}
    for n in nodes:
        for field in ('text', 'content-desc', 'hint', 'tooltip-text', 'state-description'):
            value = n.get(field, '').strip()
            if not value:
                continue
            key = _key(value)
            check(key not in others and not any(x in key for x in others if len(x) >= 2),
                  '控件身份指向既有分身')
            check(not re.search(r'(?i)[a-z]\w*(?:\.[a-z]\w*){2,}', value)
                  or value == PROBE, '控件存在其他应用身份')
            if re.search(r'(?<![a-z0-9])atw\s+', key):
                check(value in (name, LABEL), '控件身份与目标名称冲突')


def _texts(ns):
    return {n.get(k) for n in ns for k in ('text', 'content-desc') if n.get(k)}


def _inventory(ns):
    check(all(n.get('package') == HOST and n.get('scrollable') != 'true'
              for n in ns), '清单存在外部窗口或离屏风险')
    labels = [n for n in ns if n.get('resource-id') == NAME]
    names = [n.get('text', '') for n in labels]
    check(all(s.isprintable() and s.strip() == s and s and '…' not in s for s in names)
          and len({_key(s) for s in names}) == len(names), '清单名称缺失或冲突')
    for container in ns:
        if container.get('resource-id') == H+'ll_main':
            check(sum(n in labels for n in container.iter()) == 1 and
                  not any(c.get('resource-id') == H+'ll_main' for c in list(container.iter())[1:]),
                  '存在未命名或嵌套的分身卡片')
        if container.get('class', '').endswith(('RecyclerView', 'ListView', 'GridView')):
            for row in container:
                check(row in ns and sum(n in labels for n in row.iter()) == 1,
                      '清单存在无法识别的行')
    return sorted(names)


def home(ns):
    check(by_id(ns, ADD).get('enabled') == 'true' and
          by_id(ns, H + 'btn_menu').get('enabled') == 'true' and
          not any(n.get('resource-id') in (H + 'et_search_keyword', H + 'll_task',
                  H + 'tv_btn_ok', H + 'tv_btn_no') for n in ns), '未确认首页')
    names = _inventory(ns)
    check(names or any(n.get('class', '').endswith(('RecyclerView', 'GridView'))
                       for n in ns) or _texts(n for n in ns if n.get('resource-id') != ADD) & {'暂无分身', '还没有分身', '暂无克隆', '还没有克隆应用',
                               '添加克隆', '添加克隆应用', '创建分身'}, '未确认首页空清单')
    return names


def tasks(ns):
    check('任务管理' in _texts(ns) and not any(n.get('resource-id') in
          (ADD, H + 'll_task', H + 'tv_btn_ok') for n in ns), '未确认任务管理页')
    names = _inventory(ns)
    if any(n.get('resource-id') == H+'tv_empty_tip' for n in ns):
        tip = by_id(ns, H+'tv_empty_tip')
        check(not names and tip.get('text') == '没有运行克隆的应用程序'
              and tip.get('class') == 'android.widget.TextView'
              and not any(n.get('resource-id') in (H+'ll_main', H+'tv_btn') or
                          (n.get('clickable') == 'true' and n.get('resource-id') != H+'iv_back')
                          for n in ns), '空任务证据冲突')
        return []
    check(names or any(n.get('class', '').endswith(('RecyclerView', 'ListView'))
                       for n in ns) or _texts(ns) & {'暂无任务', '暂无运行中的应用', '暂无运行任务',
                       '没有正在运行的应用', '暂无运行中的分身'}, '缺少任务清单证据')
    return names


def _row(ns, name, existing=()):
    label = one(n for n in ns if n.get('resource-id') == NAME and n.get('text') == name)
    cards = [n for n in ns if n.get('resource-id') == H+'ll_main' and label in n.iter()]
    row = one(cards)
    check(by_id(list(row.iter()), NAME) is label and all(n in ns for n in row.iter())
          and sum(n.get('resource-id') == H+'ll_main' for n in row.iter()) == 1,
          '无法核实分身行')
    prior = existing or [n.get('text', '') for n in ns if n.get('resource-id') == NAME]
    _consistent(row.iter(), name, prior)
    return row


def _logo(row):
    icon = by_id(list(row.iter()), H+'iv_logo')
    check(icon.get('clickable') == icon.get('long-clickable') == icon.get('enabled') == 'true'
          and icon.get('class') == 'android.widget.ImageView', '缺少同卡启动图标')
    return icon


def _stop(row):
    button = by_id(list(row.iter()), H+'tv_btn')
    check(button.get('text') == '停止' and not button.get('content-desc') and button.get('enabled') == 'true'
          and one(n for n in row.iter() if n.get('clickable') == 'true') is button,
          '停止按钮不属于唯一任务行')
    return button


def _options(ns, token, *, expected=LABEL):
    check(all(n.get('package') == HOST and n.get('resource-id') not in
              (ADD, NAME, H+'tv_btn_no', H+'tv_btn_del') for n in ns), '配置窗口不明确')
    _fixture_identity(ns, required=False)
    name = by_id(ns, H+'et_name')
    _consistent(ns, name.get('text', ''), ())
    ok = by_id(ns, H+'tv_btn_ok')
    for rid in ('iv_icon', 'iv_btn_clear_name', 'tv_btn_select_icon'):
        by_id(ns, H+rid)
    check(re.fullmatch(re.escape(LABEL)+r'(?: [0-9A-F]{8})?', expected)
          and {'名称', '图标', '选择图标'} <= _texts(ns)
          and '选择应用程序' not in _texts(ns)
          and one(n for n in ns if n.get('class') == 'android.widget.EditText') is name
          and name.get('enabled') == 'true' and name.get('text') in (expected, expected+'(1)')
          and ok.get('text') == '克隆' and ok.get('class') == 'android.widget.TextView'
          and ok.get('enabled') == ok.get('clickable') == 'true'
          and all(n.get('resource-id') in {H+x for x in ('iv_back','iv_btn_clear_name',
                  'tv_btn_select_icon','tv_btn_ok','et_name')} for n in ns
                  if n.get('clickable') == 'true'), '未确认本次测试应用配置')
    return ok


def _delete_menu(ns, name, existing):
    _consistent(ns, name, existing)
    menu = by_id(ns, H+'ll_menu')
    item = by_id(ns, H+'ll_btn_delete')
    root = by_id(ns, H+'fl_main')
    check(menu in list(root) and item in list(menu) and by_id(ns, H+'iv_logo') in list(root)
          and item.get('clickable') == item.get('enabled') == 'true'
          and _texts(item.iter()) == {'删除'}
          and not any(re.search('全部|批量|所有|全局', t) for t in _texts(ns))
          and one(n for n in ns if n.get('text') == '删除') in item.iter()
          and all(n is item or n.get('clickable') != 'true' for n in item.iter())
          and all(n.get('package') == HOST and n.get('resource-id') not in
                  (ADD, NAME, H+'tv_btn_del', H+'tv_btn_ok') for n in ns),
          '单项菜单或删除父控件不明确')
    return item


def _probe(ns, status='READY', entered=''):
    pid, marker = probe(ns)
    fields = {key: by_id(ns, P + key) for key in
              ('process_id', 'marker', 'status', 'input', 'save', 'clear_marker')}
    check(len({n.get('package') for n in fields.values()}) == 1 and
          any(all(n in list(parent) for n in fields.values()) for parent in ns)
          and fields['status'].get('text') == status
          and fields['input'].get('text') == entered
          and fields['save'].get('enabled') == str(marker == 'EMPTY').lower()
          and fields['clear_marker'].get('enabled') ==
          str(marker != 'EMPTY' and status == 'READY').lower(), '夹具回执或状态不符')
    return pid, marker


def deletion_confirmation(ns, clone_name, inventory, *, menu=None):
    # The warning contains no name. It is valid only after the dedicated
    # menu of the single new card, never as a free-standing confirmation.
    check(menu is not None, '缺少单项菜单来源')
    _delete_menu(menu, clone_name, inventory)
    _consistent(ns, clone_name, inventory)
    ok = by_id(ns, H+'tv_btn_del')
    cancel = by_id(ns, H+'tv_btn_cancel')
    buttons = one(n for n in ns if ok in list(n))
    parent = one(n for n in ns if buttons in list(n))
    warning = '这将删除CloneApp中应用的所有数据,并且无法恢复。'
    check(clone_name and clone_name not in inventory
          and cancel.get('text') == '取消' and ok.get('text') == '删除'
          and all(n.get('class') == 'android.widget.TextView' for n in (cancel, ok))
          and parent.get('class') == 'android.widget.LinearLayout'
          and buttons.get('class') == 'android.widget.RelativeLayout'
          and len(parent) == 3 and parent[2] is buttons and list(buttons) == [cancel, ok]
          and [n.get('text') for n in ns if n.get('text')] == ['警告', warning, '取消', '删除']
          and parent[0].get('text') == '警告' and parent[1].get('text') == warning
          and [n for n in ns if n.get('clickable') == 'true'] == [cancel, ok]
          and all(n.get('enabled') == 'true' and not n.get('content-desc')
                  and n.get('package') == HOST and n.get('resource-id') not in (ADD, NAME)
                  for n in ns), '单项删除警告结构不符')
    return ok


class PairedPort(Port):
    paired = True

    def __init__(self, phone, capture, fixture):
        super().__init__(phone, capture)
        self.fixture = fixture
        self.note_install = None
        self.witnesses = {}
        self.picker_proofs = []
        self.inventory = self.original = self.clone_name = None
        self._next = 'home'
        self._cleanup_started = False
        self._owned = self._saved = False
        self._empty_at_launch = False
        self._processes = set()
        self._reopened = None
        self._picker_confirmation = None

    def _mark(self, key):
        self.witnesses[key] = self.proof.copy()

    def _sample(self, package=HOST):
        ns = super()._sample(package)
        _check_window(self.view.xml)
        if package == PROBE:
            check(all(n.get('package') == PROBE for n in ns), '原应用窗口不独立')
        elif not any(n.get('resource-id', '').startswith(P) for n in ns):
            check(not self.view.barrier and all(n.get('package') == HOST for n in ns),
                  '页面存在风险或其他窗口')
        if self._picker_confirmation:
            _confirm_picker(self.view.xml, *self._picker_confirmation)
        return ns

    def _fresh(self, *, front=None):
        front = front or self.phone.front
        check(self.view.front == front() and self.phone.source() == self.view.xml
              and front() == self.view.front, '动作前页面变化')

    def _before_saved_return(self):
        """Retry only a completed foreground timeout before L08 is dispatched."""
        class ForegroundTimeout(Exception):
            pass

        def foreground():
            try:
                return self.phone.front()
            except RemoteError as exc:
                # A connection failure or unknown session isn't a completed
                # server-side timeout. No raw diagnostic is added to evidence.
                if _foreground_timeout(exc, self.phone.serial):
                    raise ForegroundTimeout from None
                raise

        try:
            self._fresh(front=foreground)
        except ForegroundTimeout:
            self._mark('return_recheck')
            self.phone.guard()
            # A reading made before the timeout cannot authorize Back.
            # Re-establish ownership and repeat both checks around a new XML.
            self.fixture.check()
            try:
                self._fresh(front=foreground)
            except ForegroundTimeout:
                raise Blocked('返回前两次前台查询超时，未发送返回动作') from None

    def _activate(self, package):
        self._fresh()
        return super()._activate(package)

    def _return(self):
        check(self.view.front == HOST, '返回前台错误')
        if getattr(self, 'op', None) == 'back' and self._owned and self._saved:
            self._before_saved_return()
        else:
            self._fresh()
        self.phone.action('back', '/back', {})
        self._sample()

    def _click(self, node, action, row=None, long=False):
        """Bind the exact live element, optionally to a named card, never coordinates."""
        prop = 'long-clickable' if long else 'clickable'
        check(self.view.front == HOST and self.phone.front() == HOST and node in self.ns
              and node.get(prop) == node.get('enabled') == 'true'
              and not node.get('class', '').endswith(('EditText', 'Switch', 'CheckBox')),
              '操作控件不可用')
        context = row if row is not None else node
        words = ' '.join(controls._words(n) for n in context.iter())
        check(all(n.get('enabled') != 'false' and n.get('displayed') != 'false'
                  for n in self.ns if node in list(n.iter())), '控件所在区域不可用')
        if action in ('create', 'open_clone', 'select', 'long_press'):
            check(not controls.DESTRUCTIVE.search(words), '控件含额外删除或停止动作')
        check(not AUTH.search(words) and not controls.DENY.search(words), '操作区域含受限目标')
        check(node.get('resource-id') or _texts([node]) or row is node, '缺少语义定位')
        terms = [f'@{k}={xpath_value(node.get(k))}' for k in controls.FIELDS
                 if node.get(k)]
        terms.extend([f"@{prop}='true'", "@enabled='true'", "not(@displayed='false')"])
        if row is not None:
            terms.append(controls.row_witness(self.ns, node, row, NAME))
        if action == 'select':
            terms.append(f"not(ancestor-or-self::*[@resource-id='{H}ll_his_list'])")
        result = self.phone.cmd('POST', '/elements',
                                {'using': 'xpath', 'value': '//*[' + ' and '.join(terms) + ']'})
        element = one(result).get(W3C)
        check(isinstance(element, str) and element, '缺少元素回执')
        self._fresh()
        if action == 'create':
            self.dirty = True
        if long:
            self.phone.action(action, '/execute/sync', {'script': 'mobile: longClickGesture',
                              'args': [{'elementId': element, 'duration': 900}]})
        else:
            self.phone.action(action, '/element/' + quote(element, safe='') + '/click', {})
        self._sample()

    def _read_original(self, key):
        self.fixture.check()
        pid, marker = _probe(self._activate(PROBE))
        check(pid not in self._processes, '原应用进程身份冲突')
        self.original_process = pid
        self._mark(key)
        return sha256(marker.encode()).hexdigest(), marker

    def _add(self):
        check(home(self.ns) == self.inventory, '首页清单变化')
        self._act(by_id(self.ns, ADD))
        if (self.op == 'home' and self.required_baseline is not None
                and not any(n.get('class', '').endswith(('RecyclerView', 'EditText')) for n in self.ns)):
            check(self.required_baseline[0] == self.inventory
                  and self.required_baseline[2] == self.initial_tasks
                  and 'baseline_loading' not in self.witnesses, '复测基线变化或已复查')
            reference = getattr(self.capture, 'first_picker', None)
            window = _loading_picker(self.view.xml, reference)
            self._mark('baseline_loading')
            self._picker_confirmation = reference, window
            guard = self.phone.retry_guard
            try:
                self.phone.retry_guard = _no_nested_retry
                self._sample()
            finally:
                self.phone.retry_guard = guard
        picker(self.ns)

    def _baseline(self):
        self.inventory = home(self.ns)
        self._mark('baseline')
        check_available(self.inventory, self.token)
        self.initial_tasks = self._tasks()
        self._mark('initial_tasks')
        check(set(self.initial_tasks) <= set(self.inventory), '存在来源不明的既有任务')
        check(self._leave_tasks() == self.inventory, '任务检查后首页变化')
        self._mark('baseline_add')
        try:
            self._add()
            self._mark('baseline_picker')
            entry = getattr(self.view, 'xml', None)
            self.before_install = picker_scan.scan(self)
        finally:
            self._picker_confirmation = None
        if self.required_baseline is None and self.capture is not None:
            self.capture.first_picker = _picker_reference(entry, self.view.xml, self.before_install)
        check(not any(_key(name).startswith(_key(LABEL)) for name in self.before_install),
              '安装前存在同名候选')
        picker(self.ns)
        self._return()
        check(home(self.ns) == self.inventory, '安装前首页变化')
        self.fixture.install()
        if self.note_install is not None:
            self.note_install()
        self.original, marker = self._read_original('original')
        check(marker == 'EMPTY', '原应用非空')
        check(home(self._activate(HOST)) == self.inventory, '安装后首页变化')
        check(self.required_baseline in (None, (self.inventory, self.original, self.initial_tasks)),
              '两次基线不同')
        return dict(home=True, inventory=self.inventory, offline=True,
                    fixture=PROBE, original=self.original)

    def _select(self):
        picker(self.ns)
        after = picker_scan.scan(self)
        picker(self.ns)
        self._return()
        self._add()
        target = picker_scan.choose(self, self.before_install, after)
        self.fixture.check()
        picker(self.ns)
        row = one(row for container in self.ns
                  if container.get('class', '').endswith('RecyclerView')
                  for row in container if target in list(row.iter()))
        check(by_id(list(row.iter()), NAME).get('text') == LABEL,
              '候选行不符')
        check(target is by_id(list(row.iter()), H+'iv_btn'), '必须点击同行选择按钮')
        self._mark('preselect')
        self._click(target, 'select', row)
        _options(self.ns, self.token)
        self.config_name = by_id(self.ns, H+'et_name').get('text')
        self._mark('selected')
        return dict(fixture=PROBE, selected=True)

    def _delta(self):
        names = home(self.ns)
        name = one(n for n in names if n not in self.inventory)
        check(name == self.config_name and self.clone_name in (None, name)
              and names == sorted(self.inventory + [name]), '不是唯一新增测试分身')
        self.clone_name = name
        return _row(self.ns, name)

    def _open(self):
        row = self._delta()
        self._click(_logo(row), 'open_clone', row)
        pid, marker = _probe(self.ns)
        check(pid != self.original_process, '分身进程与原应用冲突')
        self._processes.add(pid)
        return pid, marker

    def _enter(self, process, marker):
        check(process in self._processes and self.view.front == HOST and
              _probe(self.ns) == (process, marker), '输入对象不符')
        self.input_dirty = True
        self._input(P + 'input', 'marker', self.token)
        check(_probe(self.ns, entered=self.token) == (process, marker), '输入回读失败')

    def _tasks(self):
        if self._owned:
            self._delta()
        else:
            check(home(self.ns) == self.inventory, '任务检查前清单变化')
        self._act(by_id(self.ns, H + 'btn_menu'))
        task = by_id(self.ns, H + 'll_task')
        check('任务管理' in _texts(task.iter()), '任务管理入口不明确')
        self._act(task)
        return tasks(self.ns)

    def _leave_tasks(self):
        tasks(self.ns)
        self._return()
        if any(n.get('resource-id') == H + 'll_task' for n in self.ns):
            by_id(self.ns, H + 'll_task')
            self._return()
        return home(self.ns)

    def _restart(self):
        check(_probe(self.ns)[1] == 'EMPTY', '原应用标记变化')
        self._activate(HOST)
        running = self._tasks()
        self._mark('running')
        row = self._delta_task(running)
        stop = _stop(row)
        self._click(stop, 'stop', row)
        check(tasks(self.ns) == [s for s in running if s != self.clone_name], '任务未精确停止')
        self._mark('stopped')
        self._leave_tasks()
        pid, marker = self._open()
        self._mark('reopened')
        if pid != self.process and marker == self.token:
            self._reopened = pid
        return dict(clone=self.clone_name, stopped=True, process_changed=pid != self.process,
                    opened=True, marker=marker)

    def _delta_task(self, running):
        check(self.clone_name not in self.initial_tasks and
              running == sorted(self.initial_tasks + [self.clone_name]), '任务列表与首页不符')
        return _row(self.ns, self.clone_name, self.inventory)

    def _delete(self):
        row = self._delta()
        check(self._owned and not self.input_dirty, '缺少本轮单项归属')
        self._mark('delete_row')
        self.fixture.check()
        self._click(_logo(row), 'long_press', row, long=True)
        menu = self.ns
        item = _delete_menu(menu, self.clone_name, self.inventory)
        self._mark('delete_menu')
        self._click(item, 'delete')
        self.fixture.check()
        ok = deletion_confirmation(self.ns, self.clone_name, self.inventory, menu=menu)
        self._mark('delete_dialog')
        self._click(ok, 'confirm_delete')
        check(home(self.ns) == self.inventory, '删除后首页未恢复')
        self._mark('removed')
        self._owned = False

    def _cleanup(self):
        check(self._owned, '缺少新增项归属')
        check(self._empty_at_launch, '初始值非空或无法核实，保留现场')
        if self._saved:
            check(self._reopened is not None, '没有换进程重开和写入证明，禁止清除')
            self._enter(self._reopened, self.token)
            self._mark('clear_input')
            clear = by_id(self.ns, P + 'clear_marker')
            check(clear.get('text') == 'Clear matching test marker', '清除控件不明确')
            self._click(clear, 'clear_marker')
            check(_probe(self.ns, 'CLEARED') == (self._reopened, 'EMPTY'), '标记清除未确认')
            self._mark('cleared')
            self.input_dirty = False
        check(not self.input_dirty, '测试输入状态不明')
        if any(n.get('resource-id') == P + 'process_id' for n in self.ns):
            check(probe(self.ns)[0] in self._processes, '不属于本轮进程')
            self._return()
        self._delete()
        check(self._tasks() == self.initial_tasks, '任务清单未还原')
        self._mark('final_tasks')
        check(self._leave_tasks() == self.inventory, '任务复查后首页变化')
        digest, marker = self._read_original('final_original')
        final = home(self._activate(HOST))
        self._mark('final_home')
        self.dirty = final != self.inventory or digest != self.original or marker != 'EMPTY'
        return dict(clone=self.clone_name, inventory=final, original=digest, restored=not self.dirty)

    def restore_before_create(self):
        """Recover only from recognized views with no attempted create or user input."""
        # A failed installation checkpoint or unconfirmed first activation
        # cannot be repaired by launching the probe in the recovery path.
        check(not self.dirty and not self.input_dirty and not self._owned
              and self.inventory is not None and not self.fixture.uncertain
              and (not self.fixture.owned or self.original is not None), '无法确认创建前状态')
        self._sample()
        if not any(n.get('resource-id') == ADD for n in self.ns):
            if '克隆' in _texts(self.ns):
                _options(self.ns, self.token)
                self._return()
            if not any(n.get('resource-id') == ADD for n in self.ns):
                picker(self.ns)
                self._return()
        check(home(self.ns) == self.inventory, '创建前未恢复首页')
        if self.fixture.owned:
            digest, marker = self._read_original('abort_original')
            check(marker == 'EMPTY' and self.original == digest, '原应用未核对')
            check(home(self._activate(HOST)) == self.inventory, '返回后首页变化')
        self._mark('abort_home')
        return True

    def _perform(self, op):
        token = self.token
        if op == 'home':
            return self._baseline()
        self.fixture.check()
        if op == 'add':
            self._add()
            return dict(picker=True)
        if op == 'select':
            return self._select()
        if op == 'create':
            create = _options(self.ns, token)
            check(by_id(self.ns, H+'et_name').get('text') == self.config_name, '配置名称变化')
            self._mark('options')
            try:
                self._click(create, 'create')
                self._delta()
            except Exception as exc:
                if not self.dirty:
                    raise Blocked('未派发创建操作') from None
                raise RuntimeError('创建未确认，禁止重发或删除') from exc
            self._mark('created')
            return dict(clone=self.clone_name, created=True)
        if op == 'visible':
            check(self.dirty, '没有创建派发记录')
            self._delta()
            self._sample()
            self._delta()
            self._owned = True
            return dict(clone=self.clone_name, inventory=home(self.ns))
        if op == 'launch':
            self.process, marker = self._open()
            self._empty_at_launch = marker == 'EMPTY'
            self._mark('opened')
            return dict(clone=self.clone_name, opened=True, initial_marker=marker)
        if op == 'write':
            self._enter(self.process, 'EMPTY')
            self._act(by_id(self.ns, P + 'save'))
            pid, marker = _probe(self.ns, 'SAVED', token)
            check(pid == self.process, '保存进程变化')
            self._saved = marker == token
            self._mark('saved')
            return dict(clone=self.clone_name, marker=marker)
        if op == 'back':
            check(self._saved and _probe(self.ns, 'SAVED', token) == (self.process, token),
                  '返回前分身状态变化')
            self._return()
            self._delta()
            return dict(home=True, inventory=home(self.ns))
        if op == 'isolation':
            self._delta()
            digest, marker = self._read_original('isolated')
            return dict(original=digest, marker_absent=marker == 'EMPTY')
        if op == 'restart':
            return self._restart()
        if op == 'cleanup':
            return self._cleanup()
        raise Blocked('不支持此操作')

    def perform(self, op, token):
        check(isinstance(token, str) and re.fullmatch('ATW[0-9a-f]{16}', token)
              and token == getattr(self, 'token', token)
              and not self._cleanup_started and op in OPS and (op == self._next or (op == 'cleanup' and self._owned)),
              '动作顺序或本轮标识无效')
        self._next = None
        if op == 'cleanup':
            self._cleanup_started = True
        receipt = super().perform(op, token)
        if not receipt['facts'].get('blocked') and op != 'cleanup':
            self._next = OPS[OPS.index(op) + 1]
        return receipt
