"""T038 · visible read-only catalog links in synthetic hierarchies."""
import unittest

from workbench.blind.screen import catalog_rank, interpret, navigation_view


PKG = 'org.example.demo'


def node(text='', attrs='', body=''):
    return f'<node package="{PKG}" text="{text}" enabled="true" {attrs}>{body}</node>'


def tap(text='', attrs='', body=''):
    return node(text, 'clickable="true" class="Button" ' + attrs, body)


def choices(body, reader=navigation_view):
    return reader('<hierarchy>' + body + '</hierarchy>', PKG, PKG).choices


class CatalogNavigation(unittest.TestCase):
    def test_rank_orders_eligible_actions_only(self):
        for rank, labels in enumerate((
                ('分类', '分类列表', '全部分类', '所有分类', '分类目录', '商品分类', '更多分类'),
                ('商品列表', '商品详情', '图文详情', '更多商品', '详情', '查看详情', '查看更多', '查看全部'),
                ('帮助', '推荐', '立即购买'), ('首页', '主页', '我的'))):
            for label in labels:
                with self.subTest(label=label):
                    self.assertEqual(catalog_rank(label), rank)
                    if rank < 2:
                        self.assertFalse(choices(tap(label))[0]['reason'])

    def test_bound_child_or_description_and_no_rewrite(self):
        link = tap('', 'resource-id="org.example.demo:id/tab_product_category"',
                   node('商品分类', 'resource-id="tv_title"'))
        item, = choices(link)
        self.assertEqual(item['reason'], '')
        self.assertEqual(item['selector']['child'], '商品分类')
        self.assertEqual(item['selector']['attrs']['resource-id'], 'org.example.demo:id/tab_product_category')
        self.assertFalse(choices(tap('', 'content-desc="商品详情" resource-id="btnProductDetail"'))[0]['reason'])

    def test_label_and_region_must_be_unambiguous(self):
        for link in (tap('立即查看商品详情'), tap('分类_'), tap('商品详情，继续'),
                     tap('商品详情', 'content-desc="分类"'), tap('商品详情', 'hint="其他"'),
                     tap('商品分类', 'resource-id="tab_category_magic"'),
                     tap('商品分类', 'resource-id="magic/category"'),
                     tap('查看全部', 'resource-id="btn_open_gift"'),
                     tap('分类', body=node('', 'resource-id="tv_unverified_action"')),
                     tap('商品详情', body=node('其他', 'displayed="false"')),
                     tap('', 'resource-id="分类"'), tap('', 'resource-id="product_detail"'),
                     tap('', body=node('商品详情', 'displayed="false"')),
                     tap('商品详情', 'long-clickable="true"'),
                     tap('商品详情', 'checkable="true"'),
                     tap('商品详情', body=node('', 'class="android.widget.EditText"')),
                     tap('商品分类') * 2):
            with self.subTest(link=link):
                item, = choices(link)
                self.assertTrue(item['reason'])
        parent, child = choices(tap('', 'resource-id="unknown_action"', tap('商品详情')))
        self.assertTrue(parent['reason'] and child['reason'])

    def test_related_checkout_veto_does_not_spread_across_list(self):
        for risky in (tap('加购'), tap('支付'), tap('领券'), tap('购物车'), tap('领取优惠'),
                      tap('', 'resource-id="addToCart"'), tap('', 'resource-id="cart"'),
                      tap('', 'resource-id="btn_checkout"'), tap('', 'content-desc="选择收货地址"'),
                      tap('帮助', 'hint="加购"'), tap('帮助', 'tooltip-text="cart"')):
            with self.subTest(risky=risky):
                group = tap('', body=tap('商品分类') + risky)
                outer, child, other, safe = choices(node('', 'class="ListView"', group + tap('商品详情')))
                self.assertTrue(outer['reason'] and child['reason'] and other['reason'])
                self.assertFalse(safe['reason'])
        for attrs in ('resource-id="shoppingCart"', 'content-desc="支付"', 'content-desc="订单"'):
            with self.subTest(attrs=attrs):
                self.assertTrue(choices(node('', attrs, tap('商品详情')))[0]['reason'])

    def test_account_and_consent_have_no_catalog_exception(self):
        for label in ('我的', '同意', '拒绝', '关闭', '取消', '登录', '授权', '商品订单详情'):
            with self.subTest(label=label):
                self.assertTrue(choices(tap(label))[0]['reason'])
        self.assertFalse(choices(node('我的书架', body=tap('帮助')))[0]['reason'])
        self.assertTrue(choices(tap('', 'resource-id="tab_我的"'))[0]['reason'])

    def test_archived_reader_keeps_original_choices(self):
        links = tap('商品详情') + tap('我的') + tap('帮助', 'resource-id="cart"')
        archived = choices(links, interpret)
        self.assertEqual([bool(row['reason']) for row in archived], [True, False, False])
        self.assertEqual([bool(row['reason']) for row in choices(links)], [False, True, True])
