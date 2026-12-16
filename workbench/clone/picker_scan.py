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
              and (n.get('package') == HOST or not any(n.get(k) == 'true'
                   for k in ('clickable', 'long-clickable')))
              for n in ET.fromstring(view.xml).iter() if n.get('displayed') != 'false'),
          '选择页出现其他窗口')
    check(sum(n.get('resource-id') == _HISTORY for n in port.ns) <= 1, '最近分区重复')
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
    if history:
        check(history <= inside, '最近分区位于列表外')
    areas = [n for n in ns if n.get('resource-id') == HOST+':id/ll_his_area']
    if areas:
        recent = one(areas)
        check(history and children and recent in list(children[0])
              and history <= set(recent.iter()), '最近分区归属不明')
        if first:
            check(any(n.get('text') == '最近' for n in children[0].iter() if n in live),
                  '未确认最近分区起点')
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
            check(not any(fields), '应用项与分区标题混合')
            section = one(titles)
            partial = i == len(children)-1
        if any(n in history for n in row.iter()):
            check(i == 0 and not any(fields) and not titles, '最近分区与应用行混合')
        if any(n.get('text') in ('最近', '最近使用') and n.get('resource-id') != NAME for n in parts):
            check(history and any(n in history for n in row.iter()), '最近分区缺少可核对的列表')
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
        check(name.strip() and name == name.strip() and '…' not in name and name.isprintable() and
              label.get('class') == 'android.widget.TextView', '无法读取应用名称')
        rows.append((name, section, row, parts, label, button))
    check(rows, '没有完整应用行')
    # UiAutomator can still expose all three fields on a clipped row.
    heights = []
    for _, _, row, *_ in rows:
        _, y, _, z = _bounds(row)
        if top < y and z < bottom:
            heights.append(z-y)
    if not heights:
        check(not any(_bounds(row)[3] == bottom for _, _, row, *_ in rows),
              '边缘行缺少完整高度参照')
    if heights:
        check(len(set(heights)) == 1, '完整行高度不一致')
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


class _HeadedList(tuple):
    """Keep ordered names and the proof for a fixed heading on a single screen."""

    def __new__(cls, rows, parent):
        self = super().__new__(cls, (row[0] for row in rows))
        # Only window identifiers may differ between opening and reopening.
        self.layout = _shape(parent, {'window-id'})
        # Old rows can change index and position when the fixture is installed.
        movable = {'index', 'bounds', 'drawing-order', 'window-id'}
        self.ordinary = tuple((name, section, _shape(row, movable))
                              for name, section, row, *_ in rows)
        return self


class _WithHistory(tuple):
    """Verified normal rows under a separately excluded history area."""

    def __new__(cls, names, rows, opening):
        self = super().__new__(cls, names)
        self.ordinary = rows
        self.opening = opening
        return self


def _shape(node, ignored):
    return (node.tag, tuple(sorted((k, v) for k, v in node.items() if k not in ignored)),
            tuple(_shape(child, ignored) for child in node))


def _check_cells(ns, row, parts, label, button):
    left, top, right, bottom = _bounds(row)
    icon = one(n for n in parts if n.get('resource-id') == _ICON)
    cells = [_bounds(n) for n in (icon, label, button)]
    check(icon.get('class') == 'android.widget.ImageView'
          and all(left <= x < r <= right and top <= y < b <= bottom for x, y, r, b in cells)
          and cells[0][2] <= cells[1][0] and cells[1][2] <= cells[2][0],
          '选择行控件越界或重叠')
    x, y, r, b = cells[2]
    for other in ns:
        if other is row or other is button or not any(
                other.get(k) == 'true' for k in ('clickable', 'long-clickable')):
            continue
        a, t, end, stop = _bounds(other)
        check(end <= x or a >= r or stop <= y or t >= b, '选择按钮与其他可操作控件重叠')


def _single_screen(ns, box, rows, partial):
    """A fixed heading may be the list's sibling. Never infer a missing letter."""
    title_id = HOST + ':id/tv_label'
    parent_id = HOST + ':id/indexableLayout'
    contents = set(box.iter())
    titles = [n for n in ns if n.get('resource-id') == title_id and n not in contents]
    if not titles:
        return None
    parent = one(n for n in ns if n.get('resource-id') == parent_id)
    title = one(titles)
    if box[0] is not rows[0][2]:
        # A separately witnessed history area cannot supply a section for
        # normal rows. The embedded header must still establish their group.
        check(box in list(parent) and title in list(parent)
              and title.get('text') == '最近'
              and any(n.get('resource-id') == _HISTORY for n in box[0].iter()),
              '固定标题与内嵌分区冲突')
        return None
    check(title in list(parent) and box in list(parent)
          and parent.get('class') == 'android.widget.FrameLayout'
          and not partial and box.get('scrollable') == 'false'
          and all(n.get('package') == HOST and n.get('displayed') != 'false'
                  and n.get('scrollable') != 'true' for n in parent.iter())
          and not any(n.get('resource-id') in (_HISTORY, HOST+':id/ll_his_area')
                      or n.get('class', '').endswith('EditText')
                      or n.get('text') in ('最近', '最近使用', '推荐') for n in ns),
          '顶部标题不属于完整的单屏普通列表')
    left, top, right, bottom = _bounds(title)
    x, y, r, b = _bounds(parent)
    check(x <= left < right <= r and y <= top < bottom <= b, '顶部标题越界')
    ordered = []
    groups = set()
    group = None
    height = None
    previous = top
    for child in (title, *box):
        a, start, end, stop = _bounds(child)
        check((a, end) == (left, right) and start == previous and stop <= b,
              '标题与应用行未对齐')
        previous = stop
        if child.get('resource-id') == title_id:
            group = child.get('text', '')
            check(child.get('class') == 'android.widget.TextView' and not len(child)
                  and child.get('enabled') == 'true'
                  and not any(child.get(k) for k in
                              ('content-desc', 'hint', 'tooltip-text', 'state-description'))
                  and re.fullmatch('[A-Z#]', group) and group not in groups
                  and len({item[1] for item in ordered}) == len(groups)
                  and stop-start == bottom-top, '列表分区标题不完整或有冲突')
            groups.add(group)
            continue
        check(len(ordered) < len(rows) and child is rows[len(ordered)][2],
              '列表中存在其他分区或不完整行')
        name, section, row, parts, label, button = rows[len(ordered)]
        height = height or stop-start
        check(section in (None, group) and stop-start == height
              and row.get('class') == 'android.widget.LinearLayout'
              and all(n.get('enabled') == 'true' for n in parts)
              and button.get('class') == 'android.widget.ImageView'
              and button.get('clickable') == 'true' and button.get('content-desc') == '选择',
              '普通列表分区、行高或同行按钮冲突')
        _check_cells(ns, row, parts, label, button)
        ordered.append((name, group, row, parts, label, button))
    check(len(ordered) == len(rows) and len(groups) >= 2 and ordered[-1][1] == group,
          '缺少完整的分区对照')
    return _HeadedList(ordered, parent)


def _advance(port, area, fine=False):
    left, top, right, bottom = area
    x = (left + right) // 2
    start = top + (bottom-top)*3//4
    end = start - (bottom-top)*(7 if fine else 12)//100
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


def _walk(port, expected=None, target_name=LABEL):
    receipts = []
    if hasattr(port, 'picker_proofs'):
        port.picker_proofs.append(receipts)
    inventory = ()
    previous = ()
    seen = set()
    stalls = 0
    sections = ()
    ordinary = ()
    opening = None

    def complete():
        return _WithHistory(inventory, ordinary, opening) if opening else inventory

    prior = {}
    confirming = False
    for step in range(_LIMIT + 1):
        box, area, rows, partial = _page(port, not inventory)
        if hasattr(port, 'picker_proofs'):
            receipts.append(port.proof.copy())
        names = tuple(r[0] for r in rows)
        frame = tuple((r[0], r[1], r[2].get('bounds')) for r in rows), partial
        if confirming:
            check(frame == previous and not partial and box.get('scrollable') == 'true',
                  '末端复读不稳定')
            return complete()
        if frame == previous:
            stalls += 1
        else:
            check(frame not in seen, '选择列表循环')
            seen.add(frame)
            stalls = 0
        check(len(set(names)) == len(names), '列表存在重复行')
        positions = {r[0]: _bounds(r[2])[1] for r in rows}
        if previous and frame != previous:
            shared = prior.keys() & positions.keys()
            shifts = [prior[n] - positions[n] for n in shared]
            check(shifts and min(shifts) > 0 and max(shifts)-min(shifts) <= 1,
                  '行锚点未一致向上移动')
        prior = positions
        previous = frame
        overlap = 0
        if inventory:
            overlap = one((k for k in range(1, min(len(names), len(inventory))+1)
                           if inventory[-k:] == names[:k]), '无法确认连续且唯一的重叠行')
        start = len(inventory)-overlap
        for i, (_, section, *_) in enumerate(rows):
            pos = start+i
            if pos < len(sections):
                check(section is None or section == sections[pos], '重叠分区变化')
            else:
                sections += (section or (sections[-1] if sections else None),)
        if step == 0:
            if (any(n.get('resource-id') == HOST+':id/ll_his_area' for n in port.ns)
                    and any(n.get('resource-id') == _HISTORY for n in box[0].iter())):
                opening = _shape(box, {'window-id'})
            if isinstance(expected, _WithHistory):
                check(opening and opening == expected.opening and rows[0][0] == target_name
                      and rows[0][1] == 'A', '最近区或 A 组首行与安装后不符')
        if opening:
            ordinary += tuple((row[0], sections[start+i],
                               _shape(row[2], {'index', 'bounds', 'drawing-order', 'window-id'}))
                              for i, row in enumerate(rows) if i >= overlap)
        inventory += names[overlap:]
        check(len(set(inventory)) == len(inventory), '跨页重名或重复')
        fixed = _single_screen(port.ns, box, rows, partial) if step == 0 else None
        if fixed is not None:
            if expected is None:
                return fixed
            check(isinstance(expected, _HeadedList) and fixed.layout == expected.layout
                  and fixed == expected and fixed[0] == target_name,
                  '重开后顶部目标或完整列表不匹配')
            sections = tuple(item[1] for item in fixed.ordinary)
        else:
            check(not isinstance(expected, _HeadedList), '重开后缺少固定标题')
        if expected is not None:
            if box.get('scrollable') == 'false':
                check(not partial and inventory == expected, '重开后未读到完整列表')
            check(inventory == expected[:len(inventory)], '重新打开后的应用清单不一致')
            for i, (name, _, row, parts, label, button) in enumerate(rows):
                if name == target_name:
                    check(sections[start+i] == 'A' and row.get('enabled') == 'true'
                          and all(n.get('enabled') == 'true' and n.get('displayed') != 'false'
                                  and n.get('scrollable') != 'true' for n in parts)
                          and set(parts) == set(row.iter()), '无法核实 A 组中的测试应用行')
                    _fixture_identity(parts, required=False)
                    from .port import PROBE
                    check(all(n.get(k, '') in ('', target_name, PROBE, '选择')
                              for n in parts for k in ('text', 'content-desc', 'hint',
                                                       'tooltip-text', 'state-description')),
                          '选择行包含其他身份')
                    check(button.get('clickable') == 'true'
                          and button.get('content-desc') == '选择'
                          and button.get('class') == 'android.widget.ImageView'
                          and all(n in (row, button) or n.get('clickable') != 'true'
                                  for n in parts), '缺少同行唯一选择控件')
                    # Include excluded history controls when vetoing overlaps.
                    _check_cells(port.ns, row, parts, label, button)
                    return button
        scrollable = box.get('scrollable')
        check(scrollable in ('true', 'false'), '无法确认列表滚动状态')
        if scrollable == 'false' or stalls >= 2:
            check(not partial and expected is None, '未找到完整目标或未能核实列表末尾')
            return complete()
        check(step < _LIMIT, '选择列表超过扫描上限')
        # A full bottom-aligned row plus a motionless drag still needs an
        # independent stable read. Other stalled pages get a second small drag.
        if stalls and expected is None and not partial and _bounds(rows[-1][2])[3] == area[3]:
            confirming = True
            continue
        _advance(port, area, fine=partial or stalls > 0)
    raise AssertionError('unreachable')


def scan(port):
    return _walk(port)


def choose(port, before, after, *, target_name=LABEL):
    check(re.fullmatch(re.escape(LABEL)+r'(?: [0-9A-F]{8})?', target_name), '测试标签格式不符')
    if isinstance(before, _HeadedList) or isinstance(after, _HeadedList):
        # Reinstalling the fixture can make a history section appear. It
        # cannot supply the candidate: compare all *ordinary* rows, and
        # require the same opening again with the regular A group first.
        check(isinstance(before, _HeadedList) and isinstance(after, (_HeadedList, _WithHistory))
              and after[0] == target_name and after.ordinary[0][1] == 'A'
              and after.ordinary[1:] == before.ordinary, '安装前后完整分区或既有行不符')
    else:
        before, after = tuple(before), tuple(after)
    check(before and len(set(before)) == len(before) and target_name not in before and after.count(target_name) == 1 and
          tuple(n for n in after if n != target_name) == before, '测试应用不是唯一新增项')
    return _walk(port, after, target_name)
