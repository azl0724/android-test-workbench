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
        item(recent, 'iv_btn', clickable='true')
    y = 160 + offset
    if section:
        item(box, text=section, bounds=f'[0,{y}][400,{y+20}]')
        y += 20
    for name in names:
        row = item(box, cls='LinearLayout', bounds=f'[0,{y}][400,{y+100}]')
        item(row, 'iv_icon')
        item(row, 'tv_name', name)
        item(row, 'iv_btn', cls='ImageView', clickable='true', **{'content-desc': '选择'})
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

    def test_stale_before_drag(self):
        p = Fake(page('Alpha', scroll=True))
        p.source = lambda: page('Other')
        with self.assertRaises(Blocked):
            picker_scan.scan(p)
        self.assertFalse(p.actions)
