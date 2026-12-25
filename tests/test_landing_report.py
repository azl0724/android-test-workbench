"""T038. Local, synthetic paired frames. No device or application data."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from test_capture_drift import PKG, PNG
from workbench.blind.common import sha
from workbench.blind.engine import blank
from workbench.blind.report import render_html, stats
from workbench.blind.screen import navigation_view, dismiss_update


def button(label, attrs=''):
    return (f'<node package="{PKG}" class="Button" clickable="true" '
            f'enabled="true" text="{label}" {attrs}/>')


HOME = button('首页', 'selected="true"')
CATEGORY = button('分类')
CONTENT = (f'<node package="{PKG}" class="androidx.RecyclerView" scrollable="true" enabled="true">'
           + button('条目甲') + button('条目乙') + '</node>')
LANDING = HOME + CATEGORY + CONTENT
DETECTED = '检测到首页结构特征'
PROMPT = (f'<node package="{PKG}" class="TextView" displayed="true" enabled="true" text="发现新版本"/>'
          + button('立即升级', 'displayed="true" resource-id="update_accept"')
          + button('×', 'displayed="true" resource-id="update_close" content-desc="关闭升级提示"'))


class LandingReport(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.task = dict(id='test', profile='explore', capture_mode='paired-v1', package=PKG,
                         status='insufficient', commit='fixture',
                         target=dict(package=PKG, app_version='1', model='fixture'))
        self.run = blank()

    def add(self, body):
        xml = '<hierarchy>' + body + '</hierarchy>'
        view = navigation_view(xml, PKG, PKG)
        previous = self.run['frames']
        name = 'frame-%04d' % (len(previous) + 1)
        (self.root/(name+'.xml')).write_bytes(xml.encode())
        (self.root/(name+'.png')).write_bytes(PNG)
        event = dict(stage='探索', target=view.state, after=name, barrier='')
        if not previous:
            row = dict(host_ms=400, interval_ms=70, bitmap_ms=45, encode_ms=90, matched=True)
            event.update(kind='launch', label='launch', before=None, source=None,
                         session_start=True, device_pairs=[row])
        else:
            event.update(kind='tap', label='分类', before=previous[-1]['name'], source=previous[-1]['state'])
        self.run['events'].append(event)
        self.run['actions'] += 1
        previous.append(dict(name=name, front=PKG, page=view.page, state=view.state, title=view.title,
                             barrier=view.barrier, notice=view.notice, xml=sha(xml.encode()), png=sha(PNG)))
        return view

    def section(self):
        saved = deepcopy(self.run)
        html, _ = render_html(self.root, self.task, self.run, stats(self.run))
        self.assertEqual(self.run, saved)
        return html.decode().partition('<h2>启动页与首页识别</h2>')[2].partition('<h2>')[0]

    def test_distinct_same_frame_signals_do_not_change_verdict(self):
        self.add(LANDING)
        section = self.section()
        self.assertIn(DETECTED, section)
        self.assertIn('业务未验证', section)
        self.assertNotIn('条目甲', section)
        self.assertFalse(stats(self.run)['minimum_met'])

    def test_missing_nested_hidden_or_ambiguous_signals(self):
        for body in [CATEGORY + CONTENT, HOME + CONTENT, HOME + CATEGORY,
                     HOME + CATEGORY + CONTENT.replace('条目乙', '条目甲'),
                     LANDING.replace('selected="true"', 'selected="false"'),
                     LANDING.replace('text="分类"', 'text="分类" selected="true"'),
                     LANDING.replace('scrollable="true"', 'displayed="false"'),
                     LANDING + HOME, LANDING + PROMPT, LANDING + button('同意并继续'),
                     LANDING + f'<node package="{PKG}" class="Dialog"/>',
                     HOME.replace('/>', '>') + CATEGORY + '</node>' + CONTENT]:
            with self.subTest(body=body):
                self.run = blank()
                self.add(body)
                self.assertIn('首页未确认', self.section())
                self.assertNotIn(DETECTED, self.section())

    def test_raw_counts_and_deduplicated_policy_are_separate(self):
        hidden = f'<node package="{PKG}" displayed="false">' + LANDING + '</node>'
        self.add(button('支付') * 2 + button('菜单') + hidden)
        section = self.section()
        self.assertIn('同包可见节点 3　可点击 3　可滚动 0', section)
        self.assertIn('去重后点击入口 2　其中风险受限 1', section)

    def test_later_tap_is_not_a_landing_frame(self):
        self.add(HOME)
        self.add(LANDING)
        self.assertNotIn(DETECTED, self.section())
        self.assertNotIn('frame-0002', self.section())
        self.run['events'][1].update(preparation='dismiss_update', label='关闭升级提示', entry_key='bad')
        self.assertNotIn('frame-0002', self.section())

    def prepared(self, second):
        op = dismiss_update(self.add(PROMPT))
        self.assertIsNotNone(op)
        self.add(second)
        self.run['events'][1].update(preparation=op['preparation'], label=op['label'], entry_key=op['key'])

    def test_verified_dismissal_links_both_frames_without_counting_business_actions(self):
        self.prepared(LANDING)
        section = self.section()
        for value in ('首次启动有效帧', '检测到可选升级提示，首页未确认', '关闭升级提示动作后的有效帧',
                      '去重后点击入口 2　其中风险受限 2', '同包可见节点 5　可点击 4　可滚动 1',
                      'href="#frame-0001"', 'href="#frame-0002"', '业务未验证'):
            self.assertIn(value, section)
        self.assertEqual(section.count(DETECTED), 1)
        self.assertEqual(self.run['entries'], [])

    def test_unchanged_prompt_is_not_a_landing_page(self):
        self.prepared(PROMPT)
        section = self.section()
        self.assertIn('frame-0002', section)
        self.assertEqual(section.count('首页未确认'), 2)
        self.assertNotIn(DETECTED, section)

    def test_no_rebinding_to_later_or_mismatched_evidence(self):
        self.prepared(LANDING)
        self.add(LANDING)
        second = self.run['events'][1]
        for key in ('before', 'source', 'target', 'stage', 'label', 'kind', 'entry_key', 'preparation'):
            with self.subTest(key=key):
                old = second[key]
                second[key] = 'wrong'
                section = self.section()
                self.assertIn('frame-0001', section)
                self.assertNotIn('frame-0002', section)
                self.assertNotIn('frame-0003', section)
                self.assertNotIn(DETECTED, section)
                second[key] = old
        self.run['frames'][1]['xml'] = 'invalid'
        self.assertNotIn(DETECTED, self.section())

    def test_unpaired_unbound_and_legacy_frames_supply_no_diagnostic(self):
        self.add(LANDING)
        launch = self.run['events'][0]
        for obj, key, changed in [(self.task, 'capture_mode', None), (self.task, 'profile', 'legacy'),
                                  (launch, 'stage', '重访'), (launch, 'target', 'wrong'),
                                  (launch['device_pairs'][0], 'matched', False),
                                  (self.run['frames'][0], 'front', 'org.other')]:
            with self.subTest(key=key):
                old = obj[key]
                obj[key] = changed
                self.assertEqual(self.section(), '')
                obj[key] = old

    def test_missing_modified_or_undecodable_evidence_is_never_positive(self):
        self.add(LANDING)
        for ext in ('xml', 'png'):
            path = self.root/('frame-0001.'+ext)
            saved = path.read_bytes()
            path.unlink()
            self.assertEqual(self.section(), '')
            path.write_bytes(b'broken')
            self.assertEqual(self.section(), '')
            self.run['frames'][0][ext] = sha(b'broken')
            self.assertEqual(self.section(), '')
            self.run['frames'][0][ext] = sha(saved)
            path.write_bytes(saved)
