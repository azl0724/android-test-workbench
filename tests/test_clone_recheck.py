"""Redrawn structural cases only. Never commit device dumps or installed-app names."""
import json
import tempfile
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET

from test_clone_port import HOST, PNG, widget
from workbench.clone import recheck
from workbench.clone.port import Blocked, nodes, fixture_row, LABEL, PROBE


class TestRecheck(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / 'capture.xml'
        self.file.with_suffix('.png').write_bytes(PNG)
        self.root = ET.Element('hierarchy')

    def picker(self):
        title = widget(self.root, 'title', '选择应用程序')
        title.attrib.pop('resource-id')
        apps = widget(self.root, 'container', cls='RecyclerView')
        apps.set('class', 'androidx.recyclerview.widget.RecyclerView')
        apps.attrib.pop('resource-id')
        for _ in range(5):
            row = widget(apps, 'row', cls='LinearLayout')
            row.attrib.pop('resource-id')
            widget(row, 'iv_icon', cls='ImageView')
            widget(row, 'tv_name', 'private-content')
            widget(row, 'iv_btn', cls='ImageButton', click=True)
        return apps

    def run_check(self, kind='picker', code=0):
        self.file.write_bytes(ET.tostring(self.root, encoding='utf-8'))
        result = StringIO()
        with redirect_stdout(result), redirect_stderr(result):
            self.assertEqual(recheck.main([kind, str(self.file)]), code)
        self.assertNotIn('private', result.getvalue())
        if code == 0:
            return json.loads(result.getvalue())['observations'][0]

    def test_structure_does_not_authorize_app_selection(self):
        apps = self.picker()
        self.assertEqual(self.run_check(), dict(view='picker', complete_rows=5))
        apps[0][1].set('text', 'ATW Probe')
        with self.assertRaises(Blocked):
            fixture_row(nodes(ET.tostring(self.root)))

    def test_title_only_or_rows_split_across_parents(self):
        apps = self.picker()
        for i, row in enumerate(apps):
            row.remove(row[i % 3])
        self.run_check(code=2)
        self.root.remove(apps)
        self.run_check(code=2)

    def test_modal_or_hidden_list(self):
        apps = self.picker()
        apps.set('displayed','false')
        self.run_check(code=2)
        apps.set('displayed','true')
        widget(self.root, 'tv_btn_ok', '同意', cls='Button')
        self.run_check(code=2)

    def test_row_label_cannot_stand_in_for_a_title(self):
        apps = self.picker()
        self.root.remove(self.root[0])
        apps[0][1].set('text','选择应用程序')
        self.run_check(code=2)

    def test_equal_hint_is_not_empty_evidence(self):
        field = widget(self.root, 'et_search_keyword', 'private-keyword', 'EditText')
        field.set('hint', 'private-keyword')
        field.set('focused','true')
        widget(self.root, 'iv_btn_search_back', cls='ImageButton')
        self.assertEqual(self.run_check('search')['initial_value'], 'hint_ambiguous')
        field.set('text','')
        self.assertEqual(self.run_check('search')['initial_value'], 'empty')
        field.set('password','true')
        self.run_check('search',2)

    def test_missing_png(self):
        self.picker()
        self.file.with_suffix('.png').unlink()
        self.run_check(code=2)

    def test_same_label_outside_the_list_or_in_a_subtitle_never_selects(self):
        apps = self.picker()
        row = apps[0]
        row.set('clickable', 'true')
        outer = widget(self.root, 'outer', cls='LinearLayout', click=True)
        widget(outer, 'tv_name', LABEL)
        widget(outer, 'package', PROBE)
        with self.assertRaises(Blocked):
            fixture_row(nodes(ET.tostring(self.root)))
        self.root.remove(outer)
        subtitle = widget(row, 'subtitle', LABEL)
        widget(row, 'package', PROBE)
        with self.assertRaises(Blocked):
            fixture_row(nodes(ET.tostring(self.root)))
        row.remove(subtitle)
        row[1].set('text', LABEL)
        with self.assertRaises(Blocked):
            fixture_row(nodes(ET.tostring(self.root)))
        row[2].set("clickable", "false")
        self.assertEqual(fixture_row(nodes(ET.tostring(self.root))).get('class'), 'android.widget.LinearLayout')
        row.remove(row[0])
        with self.assertRaises(Blocked):
            fixture_row(nodes(ET.tostring(self.root)))
