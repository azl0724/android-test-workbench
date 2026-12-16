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

    def test_equal_row_counts_can_hide_two_candidates_or_a_lost_row(self):
        from copy import deepcopy
        apps = self.picker()
        before = self.file.with_name("before.xml")
        before.write_bytes(ET.tostring(self.root))
        before.with_suffix('.png').write_bytes(PNG)
        apps.append(deepcopy(apps[0]))
        apps[-1][1].set('text', LABEL)
        for replacement, count, code in [('private-content', 1, 0), (LABEL, 2, 2),
                                          ('other', 1, 2)]:
            apps[0][1].set('text', replacement)
            self.file.write_bytes(ET.tostring(self.root))
            buf = StringIO()
            with redirect_stdout(buf), redirect_stderr(buf):
                self.assertEqual(recheck.main(['delta', str(before), str(self.file)]), code)
            self.assertNotIn('private', buf.getvalue())
            self.assertNotIn(LABEL, buf.getvalue())
            self.assertEqual(json.loads(buf.getvalue()), dict(
                rows_before=5, rows_after=6, candidates_before=0, candidates_after=count,
                prior_rows_preserved=code == 0, single_addition=code == 0))

    def test_build_label_must_match_exactly_and_still_be_unique(self):
        from copy import deepcopy
        apps = self.picker()
        before = self.file.with_name("before.xml")
        before.write_bytes(ET.tostring(self.root))
        before.with_suffix('.png').write_bytes(PNG)
        apps.append(deepcopy(apps[0]))
        apps[-1][1].set('text', LABEL + ' 1AF20C30')
        for suffix, duplicate, code in [('1AF20C30', False, 0), ('1AF20C31', False, 2),
                                        ('1af20c30', False, 2), ('', False, 2),
                                        ('1AF20C30', True, 2)]:
            if duplicate:
                apps.append(deepcopy(apps[-1]))
            self.file.write_bytes(ET.tostring(self.root))
            buf = StringIO()
            with redirect_stdout(buf), redirect_stderr(buf):
                rc = recheck.main(['delta', str(before), str(self.file), '--label-suffix', suffix])
            self.assertEqual(rc, code)
            self.assertNotIn('1AF20C30', buf.getvalue())
            self.assertNotIn('private', buf.getvalue())

    def test_structure_does_not_authorize_app_selection(self):
        apps = self.picker()
        self.assertEqual(self.run_check(), dict(view='picker', complete_rows=5))
        apps[0][1].set('text', 'ATW V03 Probe')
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


class MarkerRecheck(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.paths = [Path(folder.name) / f'private-{i}.xml' for i in range(5)]
        self.trees = []
        token = 'ATW' + 'a' * 16
        for i, pid in enumerate('abbac'):
            root = ET.Element('hierarchy')
            body = widget(root, 'body', cls='LinearLayout', pkg=PROBE)
            value = token if i in (2, 4) else 'EMPTY'
            widget(body, 'process_id', pid * 32, pkg=PROBE)
            widget(body, 'marker', value, pkg=PROBE)
            widget(body, 'status', 'SAVED' if i == 2 else 'READY', pkg=PROBE)
            widget(body, 'input', token if i == 2 else '', 'EditText', pkg=PROBE)
            widget(body, 'save', 'Save', 'Button', pkg=PROBE, enabled=value == 'EMPTY')
            self.trees.append(root)
            self.paths[i].with_suffix('.png').write_bytes(PNG)

    def verify(self, code, paths=None):
        for path, tree in zip(self.paths, self.trees):
            path.write_bytes(ET.tostring(tree))
        out = StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            self.assertEqual(recheck.main(['markers', *map(str, paths or self.paths)]), code)
        self.assertEqual(json.loads(out.getvalue()), dict(local_pairs_consistent=code == 0,
                                                          stop_action_proven=False))

    def test_five_pairs_only(self):
        self.verify(0)
        self.verify(2, self.paths[:-1])
        self.verify(2, [*self.paths[:3], self.paths[0], self.paths[4]])
        image = self.paths[4].with_suffix('.png')
        image.write_bytes(PNG[:11])
        self.verify(2)
        image.unlink()
        self.verify(2)

    def test_conflicts(self):
        for i, key, value in [(2, 0, 'd'*32), (4, 0, 'b'*32), (3, 0, 'b'*32),
                              (3, 1, 'ATW'+'a'*16), (2, 2, 'READY'), (2, 3, 'other'),
                              (4, 1, 'ATW'+'b'*16), (4, 1, 'invalid')]:
            with self.subTest(stage=i, field=key):
                n = self.trees[i][0][key]
                old = n.get('text')
                n.set('text', value)
                self.verify(2)
                n.set('text', old)

    def test_original_baseline_cannot_double_as_recheck_by_hardlink(self):
        self.verify(0)
        for ext in ('.xml', '.png'):
            with self.subTest(ext=ext):
                copy = self.paths[3].with_suffix(ext)
                original = copy.read_bytes()
                copy.unlink()
                copy.hardlink_to(self.paths[0].with_suffix(ext))
                try:
                    self.verify(2)
                finally:
                    copy.unlink()
                    copy.write_bytes(original)

    def test_hidden_duplicate_or_foreign(self):
        root = self.trees[2]
        root[0].set('displayed', 'false')
        self.verify(2)
        root[0].set('displayed', 'true')
        duplicate = widget(root, 'marker', 'EMPTY', pkg=PROBE)
        self.verify(2)
        root.remove(duplicate)
        widget(root, 'private', pkg='other')
        self.verify(2)
