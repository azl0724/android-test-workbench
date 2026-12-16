"""Single-dispatch Clone App controls. Only the queued port supplies business scope.

No coordinate or first-match fallback. A failed acknowledgement leaves the
write outcome unknown. The next operation may only follow the port's recovery
policy. Appium lookup and action are separate, non-atomic requests.
"""
import re
from urllib.parse import quote
import xml.etree.ElementTree as ET

from ..blind.device import W3C, xpath_value
from ..blind.screen import AUTH
from .lifecycle import Blocked, check_input

HOST = 'com.pengyou.cloneapp'
PROBE = 'dev.workbench.fixture.probev03'
FIXTURE = 'ATW V03 Probe'
FIELDS = ('package', 'class', 'resource-id', 'text', 'content-desc')
DENY = re.compile(
    r'账号|帐号|账户|付款|支付|转账|购买|续费|订阅|开通|充值|提现|发送|分享|发布|上传|授权|权限|'
    r'同意|允许|安装|卸载|清空|重置|清除数据|恢复出厂|批量|全部删除|删除全部|全部停止|停止全部|'
    r'\b(?:account|payment|pay|checkout|purchase|subscribe|send|share|publish|upload|grant|'
    r'allow|agree|install|uninstall|reset|wipe|erase|clear data|bulk|delete all|stop all)\b', re.I)
DESTRUCTIVE = re.compile(r'删除|停止|结束|移除|清理|\b(?:delete|stop|kill|remove|terminate|trash)\b', re.I)
ROW_ACTION = re.compile(r'(?:确认|确定)?(?:删除|停止|停止运行|结束|移除|打开|启动|取消|返回|关闭|更多|运行中|已停止|未运行)'
                        r'(?:分身|克隆)?|(?:confirm )?(?:delete|stop|remove|open|launch|cancel|close)', re.I)


def _require(test, reason):
    if not test:
        raise Blocked(reason)


def _labels(n):
    return [n.get(k).strip() for k in ('text', 'content-desc', 'hint') if n.get(k, '').strip()]


def _words(n):
    name = n.get('resource-id', '').rsplit('/', 1)[-1]
    words = ' '.join([name, *_labels(n)])
    return re.sub(r'[_\W]+', ' ', re.sub(r'([a-z])([A-Z])', r'\1 \2', words))


def row_witness(nodes, node, row, name_id):
    """A descendant label is meaningful only inside the exact sampled card."""
    _require(row in nodes and node in nodes and node in row.iter(), '控件不属于同帧同行')
    labels = [n for n in row.iter() if n.get('resource-id') == name_id]
    _require(len(labels) == 1 and labels[0] in nodes and labels[0].get('text'), '行名不唯一')
    text = xpath_value(labels[0].get('text'))
    terms = [f".//*[@resource-id={xpath_value(name_id)} and @text={text}]"]
    for key in FIELDS[:3]:
        if row.get(key):
            terms.append(f"@{key}={xpath_value(row.get(key))}")
    distance = 0
    while node is not row:
        parents = [n for n in nodes if node in list(n)]
        _require(len(parents) == 1, '控件父级不明确')
        node = parents[0]
        distance += 1
    witness = ' and '.join(terms)
    return f'ancestor::*[{distance}][{witness}]' if distance else witness


def _owner(parents, token, confirmation):
    """Require a narrow row/dialog containing this marker and no other object."""
    _require(isinstance(token, str) and re.fullmatch('ATW[0-9a-f]{16}', token), '缺少本轮标识')
    accepted = ({f'确定删除分身“{token}”？', f'确认删除分身 {token}？',
                 f'删除分身 {token}？'} if confirmation else {token})
    for i, parent in enumerate(parents, 1):
        # A sentence elsewhere on screen is not a confirmation for this
        # button. Only siblings or an explicitly named dialog may bind them.
        dialog = re.search(r'dialog|alert', parent.get('resource-id', '') + ' ' +
                           parent.get('class', ''), re.I)
        if confirmation and i > 1 and not dialog:
            continue
        _require(not re.search('ListView|RecyclerView|GridView|ScrollView|Toolbar',
                               parent.get('class', '')), '不能以整张列表证明分身归属')
        marker = []
        for n in parent.iter():
            for key in ('text', 'content-desc', 'hint'):
                value = n.get(key)
                if not value:
                    continue
                if key == 'text' and value in accepted:
                    marker.append((n, value))
                elif not confirmation and key == 'content-desc' and value == token:
                    continue
                elif not ROW_ACTION.fullmatch(value):
                    raise Blocked('停止或删除目标与本轮分身没有唯一关联')
        if marker:
            _require(len(marker) == 1 and marker[0][0].get('package') == HOST and
                     marker[0][0].get('displayed') != 'false' and
                     (marker[0][0] in list(parent) or (confirmation and dialog)),
                     '本轮标识重复或不可见')
            return i, marker[0][1]
    raise Blocked('不可对未绑定本轮标识的对象停止或删除')


def _signature(node):
    return node.tag, tuple(sorted(node.attrib.items())), tuple(_signature(c) for c in node)


def _resolve(xml, node, mode, token, scope):
    _require(isinstance(xml, str) and '<!DOCTYPE' not in xml and callable(scope), '缺少可信页面或业务前提')
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        raise Blocked('控件树无效') from None
    _require(root.tag == 'hierarchy' and scope(xml) is True, '业务前提或归属已变化')
    parents = {c: p for p in root.iter() for c in p}
    # Bounds and index can tie the supplied Element to this snapshot but never
    # disambiguate a device selector. Re-read both the target and parent context.
    target = _signature(node)
    hits = [n for n in parents if n.attrib == node.attrib and _signature(n) == target]
    _require(len(hits) == 1, '目标节点变化或无法唯一关联到证据帧')
    n = hits[0]
    ancestors = []
    p = parents[n]
    while p is not root:
        ancestors.append(p)
        p = parents[p]
    package, rid = n.get('package'), n.get('resource-id', '')
    probe = rid.startswith(PROBE + ':id/')
    _require(package == HOST or (package == PROBE and probe), '目标包不在测试范围')
    allowed = {HOST, PROBE} if probe else {HOST}
    for el in root.iter():
        if el.get('displayed') == 'false':
            continue
        _require(el.get('package') in (None, '', 'com.android.systemui') or el.get('package') in allowed,
                 '发现其他应用或系统授权窗口')
        _require(el.get('password') != 'true', '界面涉及密码')
    _require(n.get('enabled') == 'true' and all(x.get('enabled') != 'false'
             and x.get('displayed') != 'false' for x in [n, *ancestors]), '控件隐藏或不可用')
    local = [*n.iter(), *ancestors]
    words = ' '.join(_words(x) for x in local)
    _require(not AUTH.search(words) and not DENY.search(words), '账号、授权、支付、发送或全局操作受限')
    _require(not any(x.get('password') == 'true' or x.get('package') not in (*allowed, None, '')
                     for x in local), '目标区域不在授权范围')
    if probe:
        _require(isinstance(token, str) and re.fullmatch('ATW[0-9a-f]{16}', token)
                 and ((mode == 'marker' and rid == PROBE + ':id/input') or
                      (mode == 'tap' and rid == PROBE + ':id/save')), '夹具仅允许分身内输入和保存标记')
    if mode == 'tap':
        _require(n.get('clickable') == 'true' and not n.get('class', '').endswith(
            ('Switch', 'ToggleButton', 'EditText')), '目标不是可安全点击的控件')
    else:
        _require(n.get('class', '').endswith('EditText') and n.get('text', '') ==
                 (FIXTURE if mode == 'clear_search' else ''), '输入框含已有内容或清除对象不符')
        if mode == 'marker':
            _require(probe, '标记输入仅限分身夹具')
        elif mode in ('search', 'clear_search'):
            _require(re.search(r'search|query|keyword|搜索|查找', _words(n), re.I), '未确认搜索输入框')
        else:
            _require(re.search(r'name|option|名称|命名|选项', _words(n), re.I), '未确认本次分身选项')

    attrs = {k: n.get(k) for k in FIELDS if n.get(k) or (k == 'text' and k in n.attrib)}
    conditions = [f'@{k}={xpath_value(v)}' for k, v in attrs.items()]
    conditions.extend(["@enabled='true'", "not(@displayed='false')"])
    if mode == 'tap':
        conditions.append("@clickable='true'")
    child = next((label for item in list(n.iter())[1:] for label in _labels(item)
                  if label in (token, FIXTURE)), None)
    _require(n.get('class') and (rid or n.get('text') or n.get('content-desc') or child),
             '控件缺少可复核的语义定位')
    if child:
        text = xpath_value(child)
        conditions.append(f'.//*[@text={text} or @content-desc={text}]')
    if DESTRUCTIVE.search(words) or '启动' in _labels(n):
        _require(mode == 'tap' and not probe, '禁止非分身清理动作')
        distance, owner = _owner(ancestors, token, '确认删除' in _labels(n))
        conditions.append(f'ancestor::*[{distance}][.//*[@package={xpath_value(HOST)} and '
                          f'@text={xpath_value(owner)} and not(@displayed="false")]]')
    if ancestors:
        for k in FIELDS[:3]:
            if ancestors[0].get(k):
                conditions.append(f'parent::*[@{k}={xpath_value(ancestors[0].get(k))}]')
    context = tuple((p.tag, tuple(sorted(p.attrib.items()))) for p in ancestors)
    return '//*[' + ' and '.join(conditions) + ']', context, _signature(ancestors[0] if ancestors else n)


def act(phone, view, node, *, mode='tap', value=None, token=None, scope=None):
    """Revalidate the exact scoped XML and foreground before one W3C mutation."""
    _require(mode in ('tap', 'search', 'option', 'marker', 'clear_search'), '不支持该操作')
    _require(getattr(view, 'front', None) == HOST and phone.front() == HOST and
             getattr(phone, 'package', HOST) == HOST, '仅允许 Clone App 在前台执行')
    barrier = getattr(view, 'barrier', '')
    _require(not barrier or (barrier == '界面树没有目标包或有其他应用窗口' and
             node.get('resource-id', '').startswith(PROBE + ':id/')), '页面存在风险或权限提示')
    if mode == 'tap':
        _require(value is None, '点击不接受输入值')
        suffix, data = 'click', {}
    else:
        clear = mode == 'clear_search'
        if clear:
            _require(value in (None, '', FIXTURE), '不能清除非测试搜索')
        if mode == 'search':
            _require(value == FIXTURE, '搜索仅限测试夹具')
        check_input('search' if clear else mode, FIXTURE if clear else value,
                    token=token, fixture=FIXTURE, scoped=True, reversible=True)
        suffix, data = ('clear', {}) if clear else ('value', {'text': value, 'value': list(value)})
    initial = _resolve(view.xml, node, mode, token, scope)
    matches = phone.cmd('POST', '/elements', {'using': 'xpath', 'value': initial[0]})
    _require(isinstance(matches, list) and len(matches) == 1 and isinstance(matches[0], dict),
             '实时定位不唯一')
    element = matches[0].get(W3C)
    _require(isinstance(element, str) and element, '缺少设备控件回执')
    _require(_resolve(phone.source(), node, mode, token, scope) == initial and phone.front() == HOST,
             '页面、控件上下文或前台发生变化')
    return phone.action(mode, '/element/' + quote(element, safe='') + '/' + suffix, data)
