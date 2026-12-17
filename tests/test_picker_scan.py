"""No device or service required."""
from types import SimpleNamespace
import unittest
import xml.etree.ElementTree as ET

from workbench.clone import picker_scan
from workbench.clone.port import Blocked, HOST, LABEL, nodes


def item(root, key='', text='', cls='TextView', **attrs):
    attrs.update({'resource-id': HOST + ':id/' + key if key else '',
                  'package': HOST, 'text': text, 'class': 'android.widget.' + cls})
    attrs.setdefault('enabled', 'true')
    return ET.SubElement(root, 'node', attrs)


def page(*names, section='A', history=False, scroll=False, cut=False, offset=0):
    root = ET.Element('hierarchy')
    item(root, text='选择应用程序')
    box = item(root, cls='RecyclerView', bounds='[0,100][400,600]',
               scrollable='true' if scroll else 'false')
    if history:
        recent = item(box, 'll_his_list', bounds='[0,100][400,160]')
        item(recent, 'tv_name', LABEL)
        item(recent, 'iv_btn', clickable='true', bounds='[300,105][380,155]')
    y = 160 + offset
    if section:
        item(box, text=section, bounds=f'[0,{y}][400,{y+20}]')
        y += 20
    for name in names:
        row = item(box, cls='LinearLayout', bounds=f'[0,{y}][400,{y+100}]')
        item(row, 'iv_icon', cls='ImageView', bounds=f'[20,{y+20}][80,{y+80}]')
        item(row, 'tv_name', name, bounds=f'[100,{y+20}][280,{y+80}]')
        item(row, 'iv_btn', cls='ImageView', clickable='true', bounds=f'[300,{y+20}][380,{y+80}]',
             **{'content-desc': '选择'})
        y += 100
    if cut:
        item(item(box, bounds='[0,598][400,600]'), 'tv_name', 'Tail')
    return ET.tostring(root, encoding='unicode')


class Fake:
    def __init__(self, *pages):
        self.phone = self
        self.pages = iter(pages)
        self.xml = next(self.pages)
        self.actions = []

    def front(self):
        return HOST

    def source(self):
        return self.xml

    def _sample(self):
        self.view = SimpleNamespace(xml=self.xml, front=HOST, barrier='')
        self.ns = nodes(self.xml)

    def action(self, kind, path, data):
        self.actions.append((kind, path, data))
        self.xml = next(self.pages, self.xml)


class PickerScanTest(unittest.TestCase):
    def test_inventory_label_never_opens_a_payment_prompt(self):
        raw = page('Alpha', '支付宝')
        self.assertTrue(nodes(raw, picker_inventory=True))
        with self.assertRaises(Blocked):
            nodes(raw)
        with self.assertRaises(Blocked):
            nodes(raw.replace('支付宝', '确认支付'), picker_inventory=True)
        with self.assertRaises(Blocked):
            nodes(raw.replace('选择应用程序', '支付确认'), picker_inventory=True)

    def test_history_and_clipped_row(self):
        top = page('Alpha', LABEL, 'Beta', history=True, scroll=True, cut=True)
        end = page('Beta', 'Tail', section=None, scroll=True)
        p = Fake(top, end)
        inventory = picker_scan.scan(p)
        self.assertEqual(inventory, ('Alpha', LABEL, 'Beta', 'Tail'))
        self.assertEqual(len(p.actions), 3)
        kind, path, data = p.actions[0]
        self.assertEqual((kind, path), ('scroll', '/actions'))
        moves = [a['y'] for a in data['actions'][0]['actions'] if a['type'] == 'pointerMove']
        self.assertTrue(100 < moves[1] < moves[0] < 600)
        reopened = Fake(top)
        target = picker_scan.choose(reopened, ('Alpha', 'Beta', 'Tail'), inventory)
        self.assertIn(target, reopened.ns)
        self.assertIs(target, [n for n in reopened.ns if n.get('clickable') == 'true'][2])
        self.assertFalse(reopened.actions)

    def test_selection_continues_in_same_section(self):
        p = Fake(page('Alpha', 'Apple', scroll=True), page('Apple', LABEL, section=None))
        target = picker_scan.choose(p, ('Alpha', 'Apple'), ('Alpha', 'Apple', LABEL))
        self.assertIn(target, p.ns)
        self.assertEqual(len(p.actions), 1)

    def test_stuck_clipped_or_disjoint(self):
        first = page('Alpha', 'Apple', scroll=True, cut=True)
        for pages in ((first,), (first, page('Other'))):
            with self.assertRaises(Blocked):
                picker_scan.scan(Fake(*pages))
        p = Fake(first, page('Apple', 'Tail'))
        self.assertEqual(picker_scan.scan(p), ('Alpha', 'Apple', 'Tail'))

    def test_partial_even_with_button(self):
        xml = page('Alpha', 'Apple', 'Tail').replace('[0,380][400,480]', '[0,525][400,600]')
        with self.assertRaises(Blocked):
            picker_scan.scan(Fake(xml))

    def test_ambiguous_or_changed(self):
        for after in (('Alpha',), (LABEL, LABEL, 'Alpha'), ('Other', LABEL)):
            with self.assertRaises(Blocked):
                picker_scan.choose(Fake(page('Alpha', LABEL)), ('Alpha',), after)
        for xml in (page('Alpha', LABEL, section='B'), page('Other', LABEL),
                    page('Alpha', LABEL).replace('iv_icon"', 'iv_icon" clickable="true"')):
            with self.assertRaises(Blocked):
                picker_scan.choose(Fake(xml), ('Alpha',), ('Alpha', LABEL))

    def test_nested_target_and_clickable_row(self):
        root = ET.fromstring(page(LABEL, 'Beta', history=True))
        row = root[1][-2]
        row.set('clickable', 'true')
        label = row[1]
        row.remove(label)
        item(row, cls='LinearLayout').append(label)
        before, after = ('Beta',), (LABEL, 'Beta')
        def choose():
            return picker_scan.choose(Fake(ET.tostring(root, encoding='unicode')), before, after)
        self.assertTrue(choose().get('resource-id').endswith('/iv_btn'))
        row[1].set('content-desc', '删除')
        self.assertRaises(Blocked, choose)
        row[1].set('content-desc', '选择')
        row[1].set('enabled', 'false')
        self.assertRaises(Blocked, choose)

    def test_other_identity_in_current_picker_row_is_blocked(self):
        for key in ('hint', 'content-desc', 'text', 'tooltip-text', 'state-description'):
            root = ET.fromstring(page('Other', LABEL))
            for icon in root.iter():
                if icon.get('resource-id', '').endswith('/iv_icon'):
                    icon.set(key, 'ATW Probe')
            xml = ET.tostring(root, encoding='unicode')
            with self.assertRaises(Blocked):
                picker_scan.choose(Fake(xml), ('Other',), ('Other', LABEL))

    def test_fine_drag_and_stable_end(self):
        clipped = page('Alpha', 'Beta', scroll=True, cut=True)
        bottom = page('Alpha', 'Beta', 'Tail', scroll=True, offset=-20)
        p = Fake(clipped, clipped, bottom)
        self.assertEqual(picker_scan.scan(p), ('Alpha', 'Beta', 'Tail'))
        self.assertLessEqual(len(p.actions), 4)
        for item in p.actions:
            moves = [a['y'] for a in item[2]['actions'][0]['actions'] if a['type']=='pointerMove']
            self.assertTrue(100 < moves[1] < moves[0] < 600)
        for bad in (page('Alpha', 'Alpha'), page('Alpha', 'Beta', offset=10),
                    page('Alpha', 'Beta', section='B', offset=-10)):
            self.assertRaises(Blocked, picker_scan.scan, Fake(clipped, bad))

    def test_all_picker_targets_require_unobstructed_same_row_geometry(self):
        for fault in ('no_owner', 'overlay', 'recent', 'other_app', 'out_of_row', 'missing'):
            with self.subTest(fault=fault), self.assertRaises(Blocked):
                root = ET.fromstring(page(LABEL, 'Beta', history=True))
                button = root[1][-2][-1]
                rect = button.get('bounds')
                if fault in ('no_owner', 'overlay'):
                    extra = item(root, text='安装', clickable='true', bounds=rect)
                    if fault == 'no_owner':
                        del extra.attrib['package']
                elif fault == 'recent':
                    root[1][0][-1].set('bounds', rect)
                elif fault == 'other_app':
                    root[1][-1][-1].set('bounds', rect)
                elif fault == 'out_of_row':
                    button.set('bounds', '[300,300][380,340]')
                else:
                    del button.attrib['bounds']
                picker_scan.choose(Fake(ET.tostring(root, encoding='unicode')),
                                   ('Beta',), (LABEL, 'Beta'))

    def test_stale_before_drag(self):
        p = Fake(page('Alpha', scroll=True))
        p.source = lambda: page('Other')
        with self.assertRaises(Blocked):
            picker_scan.scan(p)
        self.assertFalse(p.actions)


def indexed_page(installed, window):
    """One viewport. The first group title overlays the box as its visible sibling."""
    root = ET.Element('hierarchy')
    item(root, text='选择应用程序', bounds='[0,0][400,100]')
    area = item(root, 'indexableLayout', cls='FrameLayout', bounds='[0,100][400,600]')
    box = item(area, cls='RecyclerView', bounds='[0,100][400,600]')
    groups = [('B', 'Beta'), ('C', 'Other')]
    if installed:
        groups.insert(0, ('A', LABEL))
    y = 100
    for index, (group, name) in enumerate(groups):
        item(box if index else area, 'tv_label', group, bounds=f'[0,{y}][400,{y+20}]',
             clickable='true', **{'long-clickable': 'true'})
        y += 20
        row = item(box, cls='LinearLayout', bounds=f'[0,{y}][400,{y+100}]')
        item(row, 'iv_icon', cls='ImageView', bounds=f'[20,{y+20}][80,{y+80}]')
        item(row, 'tv_name', name, bounds=f'[100,{y+20}][290,{y+80}]')
        item(row, 'iv_btn', cls='ImageView', clickable='true', bounds=f'[320,{y+20}][380,{y+80}]',
             **{'content-desc': '选择'})
        y += 100
    for n in root.iter('node'):
        n.attrib.update({'displayed': 'true', 'window-id': str(window)})
        n.attrib.setdefault('clickable', 'false')
        n.attrib.setdefault('scrollable', 'false')
    return root


class IndexedPickerTest(unittest.TestCase):
    @staticmethod
    def view(root):
        return Fake(ET.tostring(root, encoding='unicode'))

    def inventories(self):
        before = self.view(indexed_page(False, 1))
        after = self.view(indexed_page(True, 2))
        prior, current = picker_scan.scan(before), picker_scan.scan(after)
        self.assertEqual(tuple(prior), ('Beta', 'Other'))
        self.assertEqual(tuple(current), (LABEL, 'Beta', 'Other'))
        self.assertFalse(before.actions or after.actions)
        return prior, current

    def test_sibling_title_single_viewport_selects_exact_button(self):
        prior, current = self.inventories()
        reopened = self.view(indexed_page(True, 3))
        target = picker_scan.choose(reopened, prior, current)
        box = next(n for n in reopened.ns if n.get('class', '').endswith('RecyclerView'))
        self.assertEqual(box[0][1].get('text'), LABEL)
        self.assertIs(target, box[0][2])
        self.assertEqual(target.get('resource-id'), HOST + ':id/iv_btn')
        self.assertFalse(reopened.actions)

    def test_reinstall_with_separate_history_must_select_only_normal_group(self):
        root = indexed_page(True, 2)
        area = root[1]
        box, title = area
        area.remove(title)
        box.insert(0, title)
        recent = ET.Element('node', {'class': 'android.widget.LinearLayout', 'package': HOST,
                                     'bounds': '[0,0][400,100]'})
        history = item(recent, 'll_his_area', cls='LinearLayout')
        item(history, text='最近')
        group = item(history, 'll_his_list', cls='LinearLayout')
        item(group, 'tv_name', LABEL)
        item(group, 'iv_btn', cls='ImageView', clickable='true', bounds='[320,20][380,80]')
        box.insert(0, recent)
        root.remove(root[0])
        item(root, text='选择应用程序')
        area.set('bounds', '[0,0][400,600]')
        box.set('bounds', '[0,0][400,600]')
        prior = picker_scan.scan(self.view(indexed_page(False, 1)))
        current = picker_scan.scan(self.view(root))
        fresh = self.view(root)
        chosen = picker_scan.choose(fresh, prior, current)
        self.assertIs(chosen, next(n for n in fresh.ns if n.get('bounds')=='[320,140][380,200]'))
        box[-1][1].set('text', 'Replacement')
        self.assertRaises(Blocked, picker_scan.choose, self.view(root), prior, current)
        box[-1][1].set('text', 'Other')
        box[1].set('text', 'B')
        self.assertRaises(Blocked, picker_scan.choose, self.view(root), prior, current)

    def test_sibling_title_cannot_use_names_alone(self):
        prior, current = self.inventories()
        for a, b in ((tuple(prior), current), (prior, tuple(current)), (tuple(prior), tuple(current))):
            with self.subTest(before=type(a), after=type(b)), self.assertRaises(Blocked):
                picker_scan.choose(self.view(indexed_page(True, 3)), a, b)

    def test_sibling_title_reopen_rejects_changed_or_incomplete_tree(self):
        prior, current = self.inventories()
        for fault in ('missing', 'wrong_parent', 'wrong_parent_id', 'not_a', 'duplicate',
                      'hidden', 'disabled', 'clipped_first', 'misaligned_title',
                      'gap', 'scrollable', 'lost_tail', 'moved_group', 'changed_old_icon',
                      'recent', 'wrong_name_class', 'duplicate_target'):
            with self.subTest(fault=fault):
                root = indexed_page(True, 3)
                area = root[1]
                box, header = area
                if fault == 'missing':
                    area.remove(header)
                elif fault == 'wrong_parent':
                    area.remove(header)
                    root.append(header)
                elif fault == 'wrong_parent_id':
                    area.set('resource-id', HOST + ':id/other')
                elif fault == 'not_a':
                    header.set('text', '#')
                elif fault == 'duplicate':
                    area.append(ET.fromstring(ET.tostring(header)))
                elif fault == 'hidden':
                    header.set('displayed', 'false')
                elif fault == 'disabled':
                    header.set('enabled', 'false')
                elif fault == 'clipped_first':
                    box[0].set('bounds', '[0,120][400,195]')
                elif fault == 'misaligned_title':
                    header.set('bounds', '[1,100][400,120]')
                elif fault == 'gap':
                    header.set('bounds', '[0,100][400,119]')
                elif fault == 'scrollable':
                    box.set('scrollable', 'true')
                elif fault == 'lost_tail':
                    del box[-2:]
                elif fault == 'moved_group':
                    box[3].set('text', 'D')
                elif fault == 'changed_old_icon':
                    box[2][0].set('content-desc', 'Another app')
                elif fault == 'recent':
                    box[0].set('resource-id', HOST + ':id/ll_his_list')
                elif fault == 'wrong_name_class':
                    box[0][1].set('class', 'android.widget.EditText')
                elif fault == 'duplicate_target':
                    box[4][1].set('text', LABEL)
                reopened = self.view(root)
                with self.assertRaises(Blocked):
                    picker_scan.choose(reopened, prior, current)

    def test_same_names_cannot_hide_old_row_changes_during_install(self):
        for fault in ('group', 'identity', 'missing_initial_title', 'invisible_initial_title'):
            with self.subTest(fault=fault):
                prior = indexed_page(False, 1)
                if fault == 'group':
                    prior[1][0][1].set('text', 'D')
                elif fault == 'identity':
                    prior[1][0][0][0].set('content-desc', 'Another app')
                elif fault == 'missing_initial_title':
                    prior[1].remove(prior[1][1])
                else:
                    prior[1][1].set('displayed', 'false')
                with self.assertRaises(Blocked):
                    before = picker_scan.scan(self.view(prior))
                    after = picker_scan.scan(self.view(indexed_page(True, 2)))
                    picker_scan.choose(self.view(indexed_page(True, 3)), before, after)

    def test_consistent_but_unsafe_target_in_both_post_install_views(self):
        for fault in ('adjacent', 'outside', 'overlap', 'overlay', 'hint', 'label_conflict', 'recent_conflict'):
            with self.subTest(fault=fault), self.assertRaises(Blocked):
                prior = picker_scan.scan(self.view(indexed_page(False, 1)))
                root = indexed_page(True, 2)
                area = root[1]
                first = area[0][0]
                if fault in ('adjacent', 'outside', 'overlap'):
                    first[2].set('bounds', {'adjacent':'[320,260][380,320]',
                                            'outside':'[80,0][100,90]',
                                            'overlap':'[240,160][380,200]'}[fault])
                elif fault == 'hint':
                    area[1].set('hint', '最近')
                elif fault == 'overlay':
                    item(root, text='安装', clickable='true', bounds=first[2].get('bounds'))
                else:
                    header = ET.fromstring(ET.tostring(area[1]))
                    area[0].insert(0, header)
                    area[1].set('text', '最近' if fault == 'recent_conflict' else 'B')
                    prior = tuple(prior)
                current = picker_scan.scan(self.view(root))
                picker_scan.choose(self.view(root), prior, current)


def baseline_picker(window, *, loading=False, installed=False):
    """Synthetic test labels. The loading placeholder is a toolbar sibling."""
    root = ET.Element('hierarchy')
    body = root
    for name in ('FrameLayout', 'LinearLayout') * 3:
        body = item(body, cls=name)
    toolbar = item(body, cls='LinearLayout', bounds='[0,0][400,100]')
    item(toolbar, 'iv_btn_back', cls='ImageView', clickable='true',
         bounds='[0,0][48,48]', **{'content-desc': '返回'})
    title, area = indexed_page(installed, window)
    title.set('bounds', '[48,0][380,100]')
    toolbar.append(title)
    if loading:
        placeholder = item(body, 'placeholder', cls='LinearLayout')
        item(placeholder, cls='ImageView')
        item(placeholder, text='Synthetic')
    else:
        body.append(area)
    for n in root.iter('node'):
        n.attrib.update({'displayed': 'true', 'window-id': str(window)})
        for k in ('clickable', 'long-clickable', 'password', 'scrollable', 'checked', 'checkable'):
            n.attrib.setdefault(k, 'false')
    return ET.tostring(root, encoding='unicode')


class BaselinePickerTest(unittest.TestCase):
    def test_reading_installed_apps_only_extends_a_fixed_passive_title(self):
        from workbench.clone import paired_port as pp
        raw = baseline_picker(2, loading=True).replace('Synthetic', '正在加载已安装的应用列表…')
        reference = baseline_picker(1)
        for right in (300, 380, 400):
            current = raw.replace('[48,0][380,100]', f'[48,0][{right},100]')
            self.assertEqual(pp._loading_picker(current, reference), '2')
            self.assertRaises(Blocked, pp.picker, nodes(current))
        for plain in ('读取已安装应用', '获取已安装的应用', '加载已安装应用列表'):
            self.assertRaises(Blocked, pp._loading_picker, raw.replace('正在加载已安装的应用列表…', plain),
                              reference)
        raw = raw.replace('[48,0][380,100]', '[48,0][318,100]')
        for i, key, value in (
                (7, 'bounds', '[0,0][500,100]'), (8, 'bounds', '[0,0][49,48]'),
                (9, 'bounds', '[47,0][318,100]'), (9, 'bounds', '[49,0][318,100]'),
                (9, 'bounds', '[48,1][318,100]'), (9, 'bounds', '[48,0][318,101]'),
                (9, 'bounds', '[48,0][401,100]'), (9, 'bounds', '[48,0][48,100]'),
                (9, 'bounds', ''), (9, 'text', '选择安装程序'),
                (12, 'resource-id', HOST + ':id/install'), (12, 'resource-id', HOST + ':id/安装'),
                (12, 'clickable', 'true'), (12, 'hint', '加载中'), (12, 'password', 'true'),
                (12, 'text', '加载已安装的应用并授权'), (12, 'text', '加载已安装的应用，点击继续'),
                (10, 'resource-id', HOST + ':id/request_access'),
                (11, 'resource-id', HOST + ':id/installapps'), (11, 'can-open-popup', 'true'),
                (12, 'resource-id', HOST + ':id/request_access'),
                (12, 'resource-id', HOST + ':id/installapps'), (12, 'resource-id', HOST + ':id/download'),
                (12, 'can-open-popup', 'true'), (12, 'text', '获取已安装应用程序'),
                (12, 'text', '正在获取已安装的应用程序…'),
                (12, 'focusable', 'true'), (12, 'accessibility-focused', 'true'),
                (12, 'text', '获取已安装的应用'), (12, 'text', '读取已安装应用'),
                (12, 'text', '正在安装的应用'), (12, 'text', '安装应用'), (12, 'text', '请稍候'),
                (12, 'text', '正在加载已安装应用失败'), (12, 'text', '获取已安装的应用程序')):
            with self.subTest(i=i, key=key, value=value), self.assertRaises(Blocked):
                tree = ET.fromstring(raw)
                list(tree.iter())[i].set(key, value)
                pp._loading_picker(ET.tostring(tree, encoding='unicode'), reference)
        for bounds in ('[47,0][380,100]', '[48,0][401,100]', '[48,0][48,100]'):
            self.assertRaises(Blocked, pp._loading_picker, raw, reference.replace('[48,0][380,100]', bounds))
        # A width change in the real list remains a mismatch on confirmation.
        full = baseline_picker(2)
        pp._confirm_picker(full, reference, '2')
        self.assertRaises(Blocked, pp._confirm_picker,
                          full.replace('[48,0][380,100]', '[48,0][318,100]'), reference, '2')

    def test_placeholder_never_qualifies_as_a_picker(self):
        from workbench.clone import paired_port as pp
        raw = baseline_picker(2, loading=True)
        reference = baseline_picker(1)
        self.assertRaises(Blocked, pp.picker, nodes(raw))
        self.assertRaises(Blocked, picker_scan.scan, Fake(raw))
        self.assertEqual(pp._loading_picker(raw, reference), '2')
        self.assertRaises(Blocked, pp._loading_picker, raw, None)
        self.assertRaises(Blocked, pp._loading_picker, raw, reference.replace('iv_btn_back', 'other'))
        self.assertIsNone(pp._picker_reference(reference, reference, ('Beta', 'Other')))
        for i, key, value in (
                (1, 'window-id', '3'), (1, 'displayed', 'false'), (2, 'package', 'other'),
                (2, 'clickable', 'true'), (3, 'password', 'true'), (4, 'checkable', 'true'),
                (5, 'checked', 'true'), (6, 'scrollable', 'true'), (7, 'long-clickable', 'true'),
                (8, 'content-desc', 'Other'), (9, 'text', 'Other'), (10, 'hint', 'Other'),
                (10, 'resource-id', HOST+':id/indexableLayout'), (10, 'resource-id', HOST+':id/dialog'),
                (11, 'content-desc', 'Continue'), (11, 'tooltip-text', 'Hidden'),
                (12, 'state-description', 'Other'), (12, 'class', 'android.widget.EditText'),
                (12, 'context-clickable', 'true'), (12, 'dismissable', 'true'),
                (12, 'selected', 'true'), (12, 'focused', 'true'), (12, 'error', '登录失败'),
                (12, 'text', '加载失败'), (12, 'text', '网络异常'), (12, 'text', '请重试'),
                (12, 'text', '打开隐私设置'), (12, 'text', 'Continue'), (12, 'text', 'Agree and proceed'),
                (12, 'text', ''), (12, 'text', '账户'), (12, 'text', '登录'), (12, 'text', '授权'),
                (12, 'text', '确认'), (12, 'text', '删除'), (12, 'text', 'allow access')):
            with self.subTest(index=i, key=key, value=value), self.assertRaises(Blocked):
                tree = ET.fromstring(raw)
                list(tree.iter())[i].set(key, value)
                pp._loading_picker(ET.tostring(tree, encoding='unicode'), reference)
        tree = ET.fromstring(raw)
        item(tree, text='Extra')
        self.assertRaises(Blocked, pp._loading_picker, ET.tostring(tree, encoding='unicode'), reference)
