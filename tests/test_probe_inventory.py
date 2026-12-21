"""Independent XML probes only. No device, capture, replay or model access."""
import unittest
from unittest.mock import patch

from workbench.blind.screen import interpret, navigation_view, probe_inventory


PKG = 'org.example.navigation'


def node(text='', attrs='', body=''):
    return f'<node package="{PKG}" text="{text}" {attrs}>{body}</node>'


def button(text, attrs='', body=''):
    return node(text, 'clickable="true" enabled="true" class="Button" ' + attrs, body)


def page(*nodes):
    return '<hierarchy>' + ''.join(nodes) + '</hierarchy>'


class ProbeInventory(unittest.TestCase):
    def counts(self, sources, controls, repeated, navigable):
        result = probe_inventory(sources, PKG)
        self.assertEqual(result, dict(reads=len(sources), controls=controls,
                                     repeated=repeated, navigable=navigable))
        self.assertTrue(all(type(v) is int for v in result.values()))

    def test_only_counts_of_first_visible_taps_including_restricted_controls(self):
        def probe(i):
            return page(button('帮助'), button('支付'), button('未识别的私人标题'),
                        button('新闻' if i % 2 else '更多', f'content-desc="私人描述{i}"'),
                        button('返回'), node(attrs='scrollable="true" class="ListView"'),
                        node(attrs='displayed="false"', body=button('关于')))
        for length in range(2, 6):
            with self.subTest(length=length):
                self.counts(tuple(probe(i) for i in range(length)), 4, 3, 1)
        self.counts([page(node('内容')), page(node('变化'))], 0, 0, 0)
        self.counts([page(button('帮助')), page(button('返回'))], 1, 0, 0)
        self.counts([page(button('返回')), page(button('帮助'))], 0, 0, 0)

    def test_reappearance_after_intermediate_change_does_not_restore_a_control(self):
        a = page(button('帮助'), button('更多'))
        for value in ('支付', '关于', '帮助'):
            with self.subTest(value=value):
                b = page(button('帮助'), button(value))
                self.counts([a, b, a], 2, int(value != '帮助'), int(value != '帮助'))

    def test_duplicate_and_overlapping_selectors_including_child_locators(self):
        for source, expected in (
            (page(button('帮助'), button('帮助')), 0),
            (page(button('支付'), button('支付')), 0),
            (page(button('帮助'), button('帮助', 'resource-id="other"')), 1),
            (page(button('', body=node('帮助')),
                  button('', 'resource-id="other"', node('', 'content-desc="帮助"'))), 1),
        ):
            with self.subTest(expected=expected):
                self.counts([source, source], 2, expected, expected)

    def test_same_selector_at_different_positions_is_not_a_repeat(self):
        self.counts([page(button('更多'), button('新闻')),
                     page(button('购买'), button('更多'))], 2, 0, 0)
        hidden = node('占位', 'displayed="false"')
        self.counts([page(hidden, button('帮助')), page(button('帮助'), hidden)], 1, 0, 0)

    def test_lineage_bounds_and_full_subtree_remain_exact(self):
        for before, after in (
            (button('帮助', 'bounds="[1,2][3,4]"'), button('帮助', 'bounds="[2,3][4,5]"')),
            (node('甲', body=button('帮助')), node('乙', body=button('帮助'))),
            (node(attrs='index="0"', body=button('帮助')),
             node(attrs='index="1"', body=button('帮助'))),
            (button('帮助', body=node(attrs='hint="甲"')),
             button('帮助', body=node(attrs='hint="乙"'))),
            (button('剩余 5 秒'), button('剩余 4 秒')),
        ):
            with self.subTest(before=before):
                self.counts([page(before), page(after)], 1, 0, 0)

    def test_clickable_ancestor_keeps_sibling_risk_in_scope(self):
        def grouped(label):
            return page(button('首页', body=button('帮助') + node(label)), button('菜单'))
        self.counts([grouped('目录'), grouped('删除')], 3, 1, 1)
        self.counts([grouped('删除')] * 2, 3, 3, 1)

    def test_shared_parent_and_disabled_tap_keep_original_reasons(self):
        group = button('首页', body=button('帮助') + button('关于'))
        disabled = button('菜单').replace('enabled="true"', 'enabled="false"')
        a = page(group, disabled)
        self.counts([a, a], 4, 4, 2)

    def test_count_limit_applies_before_deduplication(self):
        duplicate = button('帮助')
        self.counts([page(duplicate * 10_000)] * 2, 10_000, 0, 0)
        self.assertIsNone(probe_inventory([page(duplicate * 10_001)] * 2, PKG))

    def test_reject_entire_inventory_on_barrier_ownership_or_state_failure(self):
        a = page(button('帮助'), node('甲', 'resource-id="title"'))
        for invalid in (
            '<hierarchy/>', '<broken', None, 1, '',
            a.replace('帮助', '请先登录'),
            a.replace('甲', '乙'),
            a.replace('enabled="true"', 'enabled="false"'),
            a.replace('Button', 'ImageButton'),
            a.replace('clickable="true"', 'clickable="false"'),
            a.replace(PKG, 'com.android.systemui', 1),
            a.replace(f'package="{PKG}"', '', 1),
            a.replace('</node>', 'unexpected text</node>', 1),
            a.replace('</hierarchy>', '<node package="org.other" displayed="false"/></hierarchy>'),
        ):
            with self.subTest(invalid=invalid):
                self.assertIsNone(probe_inventory([a, invalid, a], PKG))

    def test_invalid_input_and_diagnostic_exception_are_silent(self):
        xml = page(button('帮助'))
        for sources in (None, xml, [], [xml], [xml] * 6):
            self.assertIsNone(probe_inventory(sources, PKG))
        for package in (None, 1, '', 'org.other'):
            self.assertIsNone(probe_inventory([xml] * 2, package))
        with patch('workbench.blind.screen._probe_locations', side_effect=RuntimeError('private')):
            self.assertIsNone(probe_inventory([xml] * 2, PKG))
        with patch('workbench.blind.screen.drift_categories', return_value=('unknown',)):
            self.assertIsNone(probe_inventory([xml] * 2, PKG))

    def test_no_effect_on_archived_or_live_view(self):
        xml = page(button('帮助'), button('支付'))
        before = [reader(xml, PKG, PKG) for reader in (interpret, navigation_view)]
        self.counts([xml, xml.encode()], 2, 2, 1)
        after = [reader(xml, PKG, PKG) for reader in (interpret, navigation_view)]
        self.assertEqual(before, after)
        self.assertEqual(before[1]._drift_parts, after[1]._drift_parts)


if __name__ == '__main__':
    unittest.main()
