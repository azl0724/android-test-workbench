"""Ordered Clone App picker inventory. The caller opens a fresh picker at the top."""
import re
import xml.etree.ElementTree as ET

from .port import HOST, LABEL, NAME, _fixture_identity, check, one, picker

_HISTORY = HOST + ':id/ll_his_list'
_ICON = HOST + ':id/iv_icon'
_BUTTON = HOST + ':id/iv_btn'
_LIMIT = 48


def _bounds(node):
    match = re.fullmatch(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]', node.get('bounds', ''))
    check(match, '列表缺少可核实的范围')
    x, y, right, bottom = map(int, match.groups())
    check(x < right and y < bottom, '列表范围无效')
    return x, y, right, bottom


def listed(ns):
    history = {c for n in ns if n.get('resource-id') == _HISTORY for c in n.iter()}
    return [n for n in ns if n not in history]


def _page(port, first):
    port._sample()
    view = port.view
    check(view.front == HOST and not view.barrier and port.phone.front() == HOST,
          '应用选择页前台或安全条件已改变')
    check(all(n.get('package') in (None, '', HOST, 'com.android.systemui')
              for n in ET.fromstring(view.xml).iter() if n.get('displayed') != 'false'),
          '选择页出现其他窗口')
    history = {c for n in port.ns if n.get('resource-id') == _HISTORY for c in n.iter()}
    ns = listed(port.ns)
    picker(ns)
    live = set(ns)
    box = one(n for n in ns if n.get('class', '').endswith('RecyclerView'))
    check(box.get('enabled') == 'true', '列表不可用')
    area = _bounds(box)
    left, top, right, bottom = area
    rows = []
    section = None
    partial = False
    inside = set(box.iter())
    check(not any(n not in inside and (n.get('resource-id') == NAME or
              n.get('text') == LABEL) for n in ns), '存在列表外应用项')
    children = [r for r in box if r in live]
    last = top
    for i, row in enumerate(children):
        parts = [n for n in row.iter() if n in live]
        x, y, end, z = _bounds(row)
        check(left <= x < end <= right and last <= y < z <= bottom, '列表行重叠或越界')
        last = z
        fields = [[n for n in parts if n.get('resource-id') == rid]
                  for rid in (_ICON, NAME, _BUTTON)]
        check(all(len(group) <= 1 for group in fields), '同一应用行含重复控件')
        titles = [n.get('text') for n in parts if n.get('resource-id') != NAME and
                  n.get('class', '').endswith('TextView') and
                  re.fullmatch('[A-Z#]', n.get('text', ''))]
        if titles:
            section = one(titles)
        if not any(fields) and (titles or any(n in history for n in row.iter()) or
                                any(n.get('text') in ('最近', '最近使用') for n in parts)):
            continue
        if not all(fields):
            check((not first and i == 0 and y == top) or (i == len(children)-1 and z == bottom),
                  '列表中间存在不完整应用行')
            partial = z == bottom
            continue
        _, label, button = (a[0] for a in fields)
        name = label.get('text', '')
        check(name.strip() and name == name.strip() and
              label.get('class') == 'android.widget.TextView', '无法读取应用名称')
        rows.append((name, section, row, parts, label, button))
    check(rows, '没有完整应用行')
    # UiAutomator can still expose all three fields on a clipped row.
    heights = []
    for _, _, row, *_ in rows:
        _, y, _, z = _bounds(row)
        if top < y and z < bottom:
            heights.append(z-y)
    if heights:
        _, y, _, z = _bounds(rows[-1][2])
        if z == bottom and z-y < min(heights):
            partial = True
            rows.pop()
        check(rows, '缺少完整重叠行')
        _, y, _, z = _bounds(rows[0][2])
        if y == top and z-y < min(heights):
            check(not first, '选择页未从列表顶部开始')
            rows.pop(0)
    check(rows, '无法确认应用行范围')
    return box, area, rows, partial


def _advance(port, area):
    left, top, right, bottom = area
    x = (left + right) // 2
    start = top + (bottom-top)*3//4
    end = top + (bottom-top)*2//5
    check(left < x < right and top < end < start < bottom, '列表内无安全滑动距离')
    # Slow upward drag, then hold to avoid flinging past the overlap.
    steps = [
        dict(type='pointerMove', duration=0, x=x, y=start, origin='viewport'),
        dict(type='pointerDown', button=0),
        dict(type='pointerMove', duration=600, x=x, y=end, origin='viewport'),
        dict(type='pause', duration=180),
        dict(type='pointerUp', button=0),
    ]
    phone = port.phone
    check(phone.source() == port.view.xml and phone.front() == HOST, '滑动前页面已改变')
    phone.action('scroll', '/actions', {'actions': [
        dict(type='pointer', id='picker', parameters={'pointerType': 'touch'}, actions=steps)]})


def _walk(port, expected=None):
    receipts = []
    if hasattr(port, 'picker_proofs'):
        port.picker_proofs.append(receipts)
    inventory = ()
    previous = ()
    seen = set()
    stalls = 0
    group = None
    for step in range(_LIMIT + 1):
        box, area, rows, partial = _page(port, not inventory)
        if hasattr(port, 'picker_proofs'):
            receipts.append(port.proof.copy())
        names = tuple(r[0] for r in rows)
        frame = tuple((r[0], r[1], r[2].get('bounds')) for r in rows), partial
        if frame == previous:
            stalls += 1
        else:
            check(frame not in seen, '选择列表循环')
            seen.add(frame)
            stalls = 0
        previous = frame
        overlap = 0
        if inventory:
            overlap = one((k for k in range(1, min(len(names), len(inventory))+1)
                           if inventory[-k:] == names[:k]), '无法确认连续且唯一的重叠行')
        inventory += names[overlap:]
        if expected is not None:
            check(inventory == expected[:len(inventory)], '重新打开后的应用清单不一致')
            for name, section, row, parts, label, button in rows:
                group = section or group
                if name == LABEL:
                    check(group == 'A' and row.get('enabled') == 'true' and
                          label.get('enabled') == button.get('enabled') == 'true' and
                          label in list(row) and
                          all(n.get('scrollable') != 'true' for n in parts),
                          '无法核实 A 组中的测试应用行')
                    _fixture_identity(parts, required=False)
                    target = one(n for n in parts if n.get('clickable') == 'true')
                    check(target in (row, button) and target.get('enabled') == 'true',
                          '缺少同行唯一选择控件')
                    return target
        scrollable = box.get('scrollable')
        check(scrollable in ('true', 'false'), '无法确认列表滚动状态')
        if scrollable == 'false' or stalls >= 2:
            check(not partial and expected is None, '未找到完整目标或未能核实列表末尾')
            return inventory
        check(step < _LIMIT, '选择列表超过扫描上限')
        _advance(port, area)


def scan(port):
    return _walk(port)


def choose(port, before, after):
    before, after = tuple(before), tuple(after)
    check(before and LABEL not in before and after.count(LABEL) == 1 and
          tuple(n for n in after if n != LABEL) == before, '测试应用不是唯一新增项')
    return _walk(port, after)
