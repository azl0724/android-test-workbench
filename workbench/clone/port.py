"""Single-owner Appium adapter for the queue. No device entry point.

Named controls below are *requirements*, never claims that a given product
version exposes them. Absence, ambiguity or an unrelated foreground blocks.
"""
from hashlib import sha256
import re
import xml.etree.ElementTree as ET

from ..blind.common import put, canonical, sha
from ..blind.screen import interpret, signature
from ..blind.device import identify
from . import controls
from .lifecycle import Blocked

HOST = 'com.pengyou.cloneapp'
PROBE = 'dev.workbench.fixture.cloneprobe'
LABEL = 'ATW Probe'
NAME = HOST + ':id/tv_name'
ADD = HOST + ':id/iv_btn_create'
HAZARD = re.compile(r'获取已安装的应用程序|授予|允许访问|同意并|请输入密码|请登录|付费|支付|发送给|'
                    r'充值|订阅|验证码|永久删除所有|确认付款|purchase|authorize|allow access', re.I)


def check(ok, msg):
    if not ok:
        raise Blocked(msg)


def nodes(xml, *, picker_inventory=False):
    root = ET.fromstring(xml)
    visible = []
    def visit(n):
        if n.get('displayed') == 'false':
            return
        if n.get('package') in (PROBE, HOST):
            visible.append(n)
        for child in n:
            visit(child)
    visit(root)
    # A non-actionable app name in a structurally verified picker is not a prompt.
    # Restrict this exception to read-only inventory. The action locator still
    # accepts only the independently attested ATW Probe row.
    inventory_labels = set()
    if picker_inventory and any(n.get('text') == '选择应用程序' for n in visible):
        inventory_labels = {n for row in _complete_rows(visible) for n in row
                            if n.get('resource-id') == NAME and n.get('text') == '支付宝'
                            and not n.get('content-desc') and n.get('clickable') != 'true'
                            and n.get('class') == 'android.widget.TextView'}
        if inventory_labels:
            picker(visible)
    check(visible and not any(n.get('password') == 'true' or
          (n not in inventory_labels and HAZARD.search(
          n.get('text','')+' '+n.get('content-desc',''))) for n in visible),
          '提示要求权限、账号或其他未获准动作，未继续')
    return visible


def one(matches, msg='缺少唯一可见控件'):
    values = list(matches)
    check(len(values) == 1, msg)
    return values[0]


def by_id(ns, rid):
    return one(n for n in ns if n.get('resource-id') == rid)


def button(ns, *names):
    return one(n for n in ns if n.get('clickable') == 'true' and n.get('enabled') == 'true'
               and (n.get('text') in names or n.get('content-desc') in names))


def home(ns):
    check(by_id(ns, ADD).get('content-desc') == '添加克隆'
          and any(n.get('text') == 'Clone App' for n in ns), '首页标识不足')
    check(not any(n.get('scrollable') == 'true' for n in ns), '首页存在离屏风险，无法核实完整清单')
    names = [n.get('text','') for n in ns if n.get('resource-id') == NAME]
    check(all(s.strip() for s in names) and len(names) == len(set(names)), '分身归属不唯一')
    check(names or any(n.get('text') in ('暂无分身','还没有分身','暂无克隆','还没有克隆应用')
                        for n in ns), '无法证实首页空清单')
    return sorted(names)


def probe(ns):
    def field(key):
        n = by_id(ns, PROBE + ':id/' + key)
        check(n.get('class') == 'android.widget.TextView', '夹具字段无法核实')
        return n.get('text','')
    process = field('process_id')
    marker = field('marker')
    check(re.fullmatch('[a-f0-9]{32}', process) and
          (marker == 'EMPTY' or re.fullmatch('ATW[0-9a-f]{16}', marker)), '测试夹具状态不完整')
    return process, marker


def owned_row(ns, token, inventory):
    check(home(ns) == sorted(inventory + [token]) and token not in inventory, '清单不再是唯一新增项')
    label = one(n for n in ns if n.get('resource-id') == NAME and n.get('text') == token)
    # Use the nearest row containing this label. Never select a button on a sibling card.
    parent = one(p for p in ns if label in list(p))
    row = [n for n in parent.iter() if n in ns]
    check(sum(n.get('resource-id') == NAME for n in row) == 1 and
          not any(n.get('scrollable') == 'true' for n in row), '无法确定唯一分身行')
    return row


def _complete_rows(ns):
    """Resolve direct visible children of the single picker list."""
    live = set(ns)
    lists = [n for n in ns if n.get('package') == HOST and
             n.get('class', '').rsplit('.', 1)[-1] == 'RecyclerView']
    if len(lists) != 1:
        return []
    rows = []
    for row in lists[0]:
        if (row not in live or row.get('package') != HOST or
                any(n.get('resource-id') == HOST+':id/ll_his_list' for n in row.iter())):
            continue
        controls = [item.get('resource-id') for item in row.iter()
                    if item in live and item.get('package') == HOST]
        if all(controls.count(HOST + ':id/' + short) == 1
               for short in ('iv_icon', 'tv_name', 'iv_btn')):
            rows.append(row)
    return rows


def picker_rows(ns):
    return len(_complete_rows(ns))


def picker(ns):
    check(not any(n.get('package') != HOST or n.get('resource-id') in
                  (ADD, HOST + ':id/tv_btn_ok', HOST + ':id/tv_btn_no') or
                  n.get('text') in ('同意', '不同意', '确认', '取消', '允许', '拒绝')
                  for n in ns), '首页、授权提示或其他窗口，不能认定为选择页')
    # A list is an observation, not permission to select a specific row.
    # fixture_row independently requires a verified package on the same row.
    controls = [n for n in ns if n.get('class', '').endswith('RecyclerView')]
    descendants = {child for control in controls for child in control.iter()}
    titles = {n.get('text', '').strip() for n in ns if n not in descendants and
              n.get('class', '').endswith('TextView')}
    exact = bool(titles & {'添加克隆', '选择应用', '添加应用', '选择要克隆的应用'})
    if not controls:
        # Retain the compact, non-scrolling picker with a dedicated search box.
        check(exact and any(n.get('class') == 'android.widget.EditText' and
              n.get('content-desc') in ('搜索应用', '搜索') for n in ns), '未确认选择应用页面')
        return True
    check((exact or '选择应用程序' in titles) and picker_rows(ns) > 0,
          '标题或可选应用行证据不足')
    return True


_PACKAGE = re.compile(r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+')


def _fixture_identity(visible, *, required):
    # Inspect only nodes returned by nodes(), which also removes hidden ancestors.
    # Text and accessibility description on the same node are one witness if equal.
    witnesses = set()
    for node in visible:
        for attr in ('text', 'content-desc'):
            value = node.get(attr, '').strip()
            if _PACKAGE.search(value):
                check(node.get('package') == HOST and value == PROBE and
                      node.get('enabled') != 'false', '出现其他包名或应用身份不明确')
                witnesses.add(node)
    check(len(witnesses) == 1 if required else len(witnesses) <= 1,
          '无法确认唯一可见的测试应用包名')


def fixture_row(ns):
    picker(ns)
    label = one(n for n in ns if n.get('text') == LABEL and n.get('class') != 'android.widget.EditText')
    if any(n.get('class', '').endswith('RecyclerView') for n in ns):
        check(label.get('resource-id') == NAME and label.get('class') == 'android.widget.TextView',
              '目标名称必须来自应用行的唯一名称字段')
        row = one((n for n in _complete_rows(ns) if label in list(n)),
                  '目标不属于唯一列表中的完整应用行')
    else:
        row = one(n for n in ns if label in list(n))
        check(label.get('resource-id') in (NAME, HOST + ':id/name') and
              row.get('class') == 'android.widget.LinearLayout', '非列表目标结构不明确')
    check(label.get('package') == row.get('package') == HOST and row.get('enabled') == 'true' and
          row.get('scrollable') != 'true' and label.get('enabled') != 'false',
          '不能从当前应用列表唯一选择测试对象')
    live = set(ns)
    candidates = [n for n in row.iter() if n in live]
    _fixture_identity(candidates, required=True)
    target = row if row.get('clickable') == 'true' else label
    check(target.get('clickable') == 'true' and
          not any(n is not target and n.get('clickable') == 'true' for n in candidates),
          '选择目标含其他可操作控件')
    return target


def option_field(ns):
    _fixture_identity(ns, required=False)
    one((n for n in ns if n.get('package') == HOST and n.get('text') == LABEL and
         n.get('class') != 'android.widget.EditText'), '未核实测试应用专属选项')
    button(ns, '创建分身','创建克隆')
    return one(n for n in ns if n.get('class') == 'android.widget.EditText'
               and n.get('content-desc') in ('分身名称','克隆名称'))


def _match_choice(view, node):
    matches = [e for e in view.choices if e['kind'] == 'tap' and
               all(node.get(k) == v for k,v in e['selector']['attrs'].items())
               and ('child' not in e['selector'] or any(e['selector']['child'] in
                    (n.get('text'), n.get('content-desc')) for n in node.iter()))]
    return matches[0] if len(matches) == 1 else None


class Port:
    def __init__(self, phone, capture):
        self.phone, self.session = phone, phone.details['session_alias']
        self.capture = capture
        self.actions = []
        self.dirty = self.input_dirty = False
        self.trace = []
        self.inventory_entries = {}
        self.required_baseline = None

    def _sample(self, package=HOST):
        self.view, self.proof = self.capture()
        check(self.view.front == package and self.phone.front() == package, '前台不属于当前步骤')
        self.ns = nodes(self.view.xml, picker_inventory=getattr(self, 'paired', False) is True)
        if package == HOST and not any(n.get('resource-id','').startswith(PROBE+':id/') for n in self.ns):
            state = self._stable(self.view)
            for e in self.view.choices:
                if e['kind'] == 'tap':
                    entry = self._choice(e)
                    key = sha(f"{state}|{entry['key']}|tap".encode())[:16]
                    self.inventory_entries.setdefault('N'+key, (self.view.state,e,entry,self.op))
        return self.ns

    def _choice(self, entry):
        import json
        copy = json.loads(canonical(entry).decode().replace(self.token, 'TEST_INSTANCE'))
        copy['key'] = signature([copy['kind'],copy['selector']])
        return copy

    def _stable(self, view):
        root = ET.fromstring(view.xml)
        for n in root.iter():
            if (n.get('resource-id') == PROBE+':id/process_id' and
                    re.fullmatch('[0-9a-f]{32}',n.get('text',''))):
                n.set('text','TEST_PROCESS')
            for key in ('text','content-desc'):
                if n.get(key):
                    n.set(key,n.get(key).replace(self.token,'TEST_INSTANCE'))
        xml = ET.tostring(root,encoding='unicode')
        return interpret(xml, HOST, view.front).state

    def _activate(self, package):
        check(package in (HOST, PROBE), '目标未获准')
        self.phone.action('activate', '/execute/sync',
                          {'script':'mobile: activateApp', 'args':[{'appId':package}]})
        return self._sample(package)

    def _input(self, rid, mode, value):
        node = by_id(self.ns, rid)
        self._act(node, mode, value)

    def _act(self, node, mode='tap', value=None):
        view, before = self.view, self.proof
        entry = _match_choice(view, node)
        raw = view.xml
        def unchanged(xml):
            # Exact equality also covers the parent row, dialog, field contents and warning text.
            return xml == raw
        controls.act(self.phone, view, node, mode=mode, value=value,
                     token=self.token, scope=unchanged)
        self._sample()
        if entry and mode in ('tap','option','search') and view.state:
            self.actions.append(dict(op=self.op if mode == 'tap' else mode, entry=entry,
                                     source=view.state, target=self.view.state,
                                     before=before, after=self.proof,
                                     normalized=dict(source=self._stable(view),
                                                     entry=self._choice(entry),
                                                     target=self._stable(self.view))))

    def _original(self):
        original = self._activate(PROBE)
        pid, marker = probe(original)
        check(all(n.get('package') == PROBE for n in original), '不是独立原应用窗口')
        self.original_process = pid
        return sha256(marker.encode()).hexdigest(), marker

    def _open(self):
        row = owned_row(self.ns, self.token, self.inventory)
        self._act(button(row, self.token, '启动'))
        process, marker = probe(self.ns)
        check(process != self.original_process, '原应用与待测分身进程身份无法区分')
        return process, marker

    def _back(self):
        pid, _ = probe(self.ns)
        check(pid != self.original_process and self.phone.front() == HOST, '只能从测试分身返回')
        self.phone.action('back', '/back', {})
        self._sample()

    def _perform(self, op):
        token = self.token
        if op == 'home':
            self.inventory = home(self.ns)
            try:
                serial, target = identify(PROBE)
            except Exception:
                raise Blocked('未确认已安装离线测试夹具，禁止选择其他应用') from None
            check(serial == self.phone.serial and target['app_version'] == '1.0' and
                  target['version_code'] == '1' and target['activity'] in
                  (PROBE+'/.MainActivity',PROBE+'/'+PROBE+'.MainActivity'), '夹具版本或设备不符')
            self.original, marker = self._original()
            check(marker == 'EMPTY', '原夹具已有数据，未修改')
            check(home(self._activate(HOST)) == self.inventory, '首页清单变化')
            check(self.required_baseline is None or self.required_baseline==(self.inventory,self.original),
                  '两轮数据基线不一致，未执行创建')
            return dict(home=True, inventory=self.inventory, original=self.original, fixture=PROBE, offline=True)
        if op == 'add':
            check(home(self.ns) == self.inventory, '首页已变')
            self._act(by_id(self.ns, ADD))
            return dict(picker=picker(self.ns))
        if op == 'select':
            picker(self.ns)
            fields = [n for n in self.ns if n.get('class') == 'android.widget.EditText' and
                      n.get('content-desc') in ('搜索应用','搜索')]
            if fields:
                search = one(fields)
                check(search.get('resource-id'), '搜索框缺少定位标识')
                check(not search.get('text'), '原搜索框非空，未改动')
                rid = search.get('resource-id')
                self.input_dirty = True
                try:
                    self._act(search, 'search', LABEL)
                    check(by_id(self.ns, rid).get('text') == LABEL, '搜索输入回读失败')
                    picker(self.ns)
                    fixture_row(self.ns)
                finally:
                    self._sample()
                    picker(self.ns)
                    if by_id(self.ns, rid).get('text') == LABEL:
                        self._input(rid, 'clear_search', None)
                    check(not by_id(self.ns, rid).get('text'), '未确认临时搜索输入恢复')
                    self.input_dirty = False
            self._act(fixture_row(self.ns))
            option_field(self.ns)
            return dict(fixture=PROBE, selected=True)
        if op == 'create':
            field = option_field(self.ns)
            self._act(field, 'option', token)
            check(option_field(self.ns).get('text') == token, '分身名称未确认')
            create = button(self.ns, '创建分身','创建克隆')
            self.dirty = True
            try:
                self._act(create)
                names = home(self.ns)
            except Exception as exc:
                # After dispatch, absence of an acknowledgement is never a reason to retry.
                raise RuntimeError('创建结果待只读核对') from exc
            return dict(clone=token, created=names == sorted(self.inventory + [token]))
        if op == 'visible':
            return dict(clone=token, inventory=home(self._sample()))
        if op == 'launch':
            self.process, marker = self._open()
            return dict(clone=token, opened=marker == 'EMPTY')
        if op == 'write':
            check(probe(self.ns) == (self.process,'EMPTY'), '分身标记基线不符')
            self._input(PROBE+':id/input', 'marker', token)
            check(probe(self.ns) == (self.process,'EMPTY') and
                  by_id(self.ns, PROBE+':id/input').get('text') == token, '分身输入不符')
            self._act(by_id(self.ns, PROBE+':id/save'))
            pid, marker = probe(self.ns)
            check(pid == self.process and by_id(self.ns, PROBE+':id/status').get('text') == 'SAVED',
                  '持久写入回执缺失')
            return dict(clone=token, marker=marker)
        if op == 'back':
            self._back()
            return dict(home=True, inventory=home(self.ns))
        if op == 'isolation':
            digest, marker = self._original()
            return dict(original=digest, marker_absent=marker == 'EMPTY')
        if op == 'restart':
            self._activate(HOST)
            row = owned_row(self.ns, token, self.inventory)
            self._act(button(row, '停止分身','停止运行'))
            stopped = owned_row(self.ns, token, self.inventory)
            check(any(n.get('text') in ('已停止','未运行') for n in stopped), '没有分身停止证据')
            pid, marker = self._open()
            return dict(clone=token, stopped=True, opened=True, marker=marker,
                        process_changed=pid != self.process)
        if op == 'cleanup':
            if self.view.front == PROBE:
                self._activate(HOST)
            if any(n.get('resource-id') == PROBE+':id/process_id' for n in self.ns):
                self._back()
            row = owned_row(self.ns, token, self.inventory)
            self._act(button(row, '删除分身','删除克隆'))
            check(any(n.get('text') in (f'确定删除分身“{token}”？', f'确认删除分身 {token}？',
                                        f'删除分身 {token}？') for n in self.ns),
                  '删除确认框未明确指向本轮测试分身')
            self._act(button(self.ns, '确认删除'))
            check(home(self.ns) == self.inventory, '删除后无法核实清单')
            digest, marker = self._original()
            final = home(self._activate(HOST))
            self.dirty = final != self.inventory or marker != 'EMPTY' or self.input_dirty
            return dict(clone=token, inventory=final, original=digest, restored=not self.dirty)
        raise Blocked('动作不在全链路中')

    def perform(self, op, token):
        self.op, self.token = op, token
        self._sample(PROBE if op == 'restart' or (op == 'cleanup' and self.phone.front() == PROBE) else HOST)
        before = self.proof
        try:
            facts = self._perform(op)
        except Blocked as exc:
            if self.proof == before:
                raise
            facts = dict(blocked=str(exc))
        receipt = dict(before=before, after=self.proof, facts=dict(safe=True, **facts))
        self.trace.append(dict(op=op, **receipt))
        put(self.phone.folder / 'observations.json', self.trace)
        return receipt
