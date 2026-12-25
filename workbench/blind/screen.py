"""Visible Android hierarchy -> conservative observations. No app rules."""
from collections import Counter
from dataclasses import dataclass
import re
import xml.etree.ElementTree as ET

from workbench.explore import _screen, _words, _RISK, _NAV
from .common import canonical, sha

AUTH = re.compile(r'登录|登陆|注册|验证码|人机验证|授权|权限申请|身份验证|密码|\b(?:log ?in|sign ?in|sign ?up|otp|captcha|password|permission|authorize|verification code)\b', re.I)
RISK = re.compile(r'开启|关闭|停止|结束|清理|修复|获取|迁移|隐藏|重启|解绑|备份|加速|解锁|更新|编辑|修改|移除|开通|兑换|分享|关注|点赞|取消|扫一扫|重置|同意|拒绝|立即|添加|安装|卸载|清理|还原|恢复|反馈|邀请|升级|创建|开关|购买|付费|续费|加入|启用|切换|绑定|复制|导出|导入|同步|申请|选择|领取|下载|\b(?:write|edit|enable|disable|toggle|switch|select|activate|active|hide|wipe|close|stop|terminate|kill|move|migrate|repair|join|like|create|update|upgrade|subscribe|publish|download|install|uninstall|trash|grant|accept|change|reward|restore|invite|rate|follow|apply|redeem|new|sync|export|import|copy|start|create|feedback|camera|capture|record)\b', re.I)
NAV = _NAV | set('帮助中心 关于我们 常见问题 更多信息 个人中心 我的 说明 教程 使用说明 常见问题解答 分类列表 服务条款 隐私政策 隐私声明 版本信息 版本记录 导航栏 导航 文章 新闻 专题 阅读 推荐 排行 榜单 精选 选项 更多选项 工具 资料 首页 个人信息 菜单栏 帮助与支持 使用指南 使用教程 问题解答 文档 更多设置 通用设置 介绍 帮助与反馈 FAQ faq support account options navigation drawer sidebar hamburger dashboard tutorials news topics recent resources privacy categories articles documentation profile me settings avatar'.lower().split()) | {
    'help center', 'user guide', 'privacy policy', 'terms of use', 'user center',
    'open navigation drawer', 'more options', 'my profile', 'about us', 'navigation menu',
    'open menu', 'my account', 'view more', 'view all', 'all categories', 'release notes'}
TIMER = re.compile(r'(?<!\d)\d{1,2}:\d{2}(?::\d{2})?(?!\d)|\b\d{10,}\b')
COUNTDOWN = re.compile(r'((?:倒计时|倒数|剩余|\bcountdown|\bremaining)\s*[:：]?\s*)'
                       r'\d+(?=\s*(?:秒|s\b|seconds?\b))', re.I)
PRIVATE = re.compile(r'[账帐][户号]|个人中心|个人信息|个人资料|用户中心|会员|钱包|收款|'
                     r'私信|发消息|短信|转发|\b(?:accounts?|profiles?|billing|wallet|'
                     r'payments?|messages?|sms|chat|checkout|subscription)\b', re.I)
NOTICE = re.compile(r'出错|加载失败|请求失败|服务异常|网络异常|加载错误|something went wrong|failed to load|unexpected error', re.I)
MUTABLE = re.compile('EditText|CheckBox|Switch|Toggle|SeekBar|RadioButton|RatingBar|Spinner|NumberPicker')
KIND = re.compile(r'^(?:iv|tv|img|btn|icon|image|button|container|item|ic|layout|navigation|nav|tab|ll|rl|fl|icon|action|toolbar|view|menu item) | (?:btn|button|view|layout|icon|item|image|tab)$')


def role(identifier):
    # Conventional Android view prefixes may be nested. Never strip risk words.
    while identifier:
        stripped = KIND.sub('',identifier).strip()
        if stripped == identifier:
            break
        identifier = stripped
    return identifier


def navigation_row(kids, labels):
    # Restrict inferred category links to single-title, non-interactive
    # disclosure rows. Neither icon count nor a trailing chevron suffices.
    if len(labels) != 1 or any(n.get('long-clickable')=='true' for n in kids):
        return False
    if not re.fullmatch(r'(?:[一-龥]{1,8}(?:列表|中心|信息|管理|指南|目录|总览|记录|详情)|'
                        r'[a-zA-Z ]{1,32} (?:list|center|management|manager|overview|history|guide|details))',
                        labels[0], re.I):
        return False
    content=[n for n in kids[1:] if n.get('class','').endswith(('TextView','ImageView'))]
    roles=[n.get('class','').rsplit('.',1)[-1] for n in content]
    return (roles in (['TextView','ImageView'],['ImageView','TextView','ImageView'])
            and content[-2].get('text')==labels[0] and not label_of(content[-1]))


def signature(data):
    return sha(canonical(data))[:24]


@dataclass
class View:
    # Leave the dataclass fields, vars(), equality and representation unchanged.
    # Only live navigation observations have the extra slot.
    __slots__ = ('__dict__', '__weakref__', '_drift_parts', '_update_key')

    page: str
    state: str
    title: str
    choices: list
    barrier: str = ''
    notice: str = ''

    def __getstate__(self):
        return vars(self).copy()


DRIFT_CATEGORIES = ('shape', 'heading', 'control', 'text', 'description', 'policy', 'unknown')


def drift_categories(before, after):
    """Compare ordered state components, never return labels or identifiers.

    A changed component is not necessarily the cause of a transition. Adding
    a node, for example, also changes the lengths of the per-node vectors.
    Archived, blocked and non-navigation views lack the full comparison data.
    """
    if before.state == after.state:
        return ()
    left = getattr(before, '_drift_parts', None)
    right = getattr(after, '_drift_parts', None)
    categories = DRIFT_CATEGORIES[:-1]
    for view, parts in ((before, left), (after, right)):
        if not (type(parts) is tuple and len(parts) == 2 + len(categories)
                and all(type(part) is str for part in parts) and parts[0] == view.state):
            return ('unknown',)
    # The ordered parent vector also encodes the number of nodes. When
    # positions no longer line up, do not attribute shifts to per-node fields.
    aligned = left[1] == right[1]
    return tuple(label for label, a, b in zip(categories, left[2:], right[2:])
                 if a != b and (aligned or label in ('shape', 'heading', 'policy'))) or ('unknown',)


def label_of(node):
    if node.get('password') == 'true':
        return []
    return [x for key in ('text', 'content-desc') if (x := node.get(key, '').strip())]


def _dynamic(text):
    # A bare long number can be an item identity. Preserve it in the state.
    return COUNTDOWN.sub(r'\1#', text)


_CATEGORIES = {'分类', '分类列表', '全部分类', '所有分类', '商品分类', '分类目录', '更多分类'}
_DETAILS = {'商品列表', '商品详情', '图文详情', '更多商品', '详情', '查看详情', '查看更多', '查看全部'}
_CATALOG = _CATEGORIES | _DETAILS
_CATALOG_IDS = {
    'category', 'categories', 'all categories', 'category list', 'category title',
    'product category', 'product categories', 'catalog', 'catalogue', 'list',
    'product list', 'goods list', 'detail', 'details', 'product detail', 'product details',
    'goods detail', 'goods details', 'more', 'view more', 'view all', 'see all',
    'title', 'text', 'label', 'icon', 'arrow', 'arrow right', 'chevron', 'chevron right',
}
_CHECKOUT = re.compile(
    r'加购|购物车|购物袋|领券|优惠券|抢购|预约|收藏(?!夹)|订单|收货地址|定位|'
    r'\b(?:cart|basket|addtocart|check out|coupons?|vouchers?|orders?|address|location|'
    r'wishlist|reserve|reservation)\b', re.I)


def catalog_rank(label):
    """Order already eligible actions. A rank never authorizes a tap."""
    if label in _CATEGORIES:
        return 0
    if label in _DETAILS:
        return 1
    if label in {'首页', '主页', '我的', 'home', 'me'}:
        return 3
    return 2


def _restricted(node, package):
    if (node.get('package') not in (None, '', package) or node.get('enabled') == 'false'
            or any(node.get(k) == 'true' for k in ('checkable', 'password', 'long-clickable'))
            or MUTABLE.search(node.get('class', ''))):
        return True
    fields = [node.get('resource-id', '').rsplit('/', 1)[-1], *label_of(node),
              node.get('hint', ''), node.get('tooltip-text', ''), node.get('state-description', '')]
    tokens = ' '.join(map(_words, fields))
    return (role(_words(fields[0])) == '我的' or any(v.strip() == '我的' for v in fields[1:])
            or any(pattern.search(tokens) for pattern in (AUTH, _RISK, RISK, PRIVATE, _CHECKOUT)))


def _catalog_id(identifier):
    if role(identifier) in _CATALOG_IDS:
        return True
    # Tab strips often name the title and the icon independently.
    return bool(identifier) and all(part in {
            'main', 'bottom', 'home', 'nav', 'navigation', 'category', 'tab', 'bar', 'item',
            'icon', 'title', 'detail', 'label', 'text', 'image', 'layout', 'container', 'iv',
            'tv', 'll', 'rl', 'fl', 'view', 'name'} for part in identifier.split())


def _catalog_link(node, kids, labels, identifiers, ancestors):
    # The title must be visible and unambiguous. Resource names can veto a
    # link, never establish one. Reject hidden descendants of the tap region.
    return (len(labels) == 1 and labels[0] in _CATALOG
            and not any(a.get('clickable') == 'true' for a in ancestors)
            and len(kids) == sum(1 for _ in node.iter())
            and all(not c.get('resource-id') or (_catalog_id(rid) and
                    re.fullmatch(r'(?:(?:[\w.]+:)?id/)?[a-zA-Z0-9_]+', c.get('resource-id')))
                    for c, rid in zip(kids, identifiers))
            and all(not c.get(k) or c.get(k).strip() == labels[0] for c in kids
                    for k in ('hint', 'tooltip-text', 'state-description')))


# A close control is never generally navigable. Only a paired, acknowledged
# launch may use the additional binding below, once, as a preparation step.
_CLOSE_LABEL = re.compile(r'关闭(?:(?:版本|软件|应用)?(?:升级|更新))?(?:提示框?|(?:提示)?弹[窗框]|对话框|窗口)?(?:按钮)?')
_ICON = re.compile(r'[×✕✖╳xX\ue000-\uf8ff]')
_UPGRADE = re.compile(r'(?:立即|马上)?(?:升级|更新)(?:至新版本|到最新版本|到最新版|新版)?')
_UPDATE_WORDS = {'update', 'upgrade'}
_CLOSE_WORDS = {'close', 'dismiss', 'cancel'}
_UPDATE_EXCLUDE = re.compile(
    r'强制|必须|不可跳过|不能跳过|无法继续|无法使用|停止服务|停止使用|退出|不再|永久|忽略|安装|同意|拒绝|隐私|协议|授权|勾选|注销|'
    r'\b(?:exit|quit|force|forced|mandatory|install|ignore|forever|never|privacy|consent|terms|opt out)\b', re.I)


def _update_control(root, visible, package, items):
    """Return only the key of the verified negative action, never the positive one."""
    if len(items) != 2 or any(c['kind'] != 'tap' or c['reason'] != '风险操作或涉及数据变更'
                              for c in items):
        return None
    # Reject hidden subtrees, unowned controls and additional interactive regions.
    if len(visible) != sum(1 for _ in root.iter()) - 1 or root.tag != 'hierarchy':
        return None
    buttons = [n for n in visible if n.get('clickable') == 'true']
    if len(buttons) != 2 or any(
            len(n) or n.get('displayed') != 'true' or n.get('enabled') != 'true'
            or not n.get('resource-id') for n in buttons):
        return None
    context = False
    for n in visible:
        if (n.get('package') != package or n.get('enabled') == 'false'
                or MUTABLE.search(n.get('class', ''))
                or any(n.get(k, 'false') != 'false' for k in (
                    'scrollable', 'checkable', 'checked', 'password', 'editable',
                    'long-clickable', 'context-clickable'))
                or any(n.get(k) for k in ('hint', 'tooltip-text', 'state-description', 'error'))):
            return None
        if n in buttons:
            continue
        rid = _words(n.get('resource-id', '').rsplit('/', 1)[-1])
        text = ' '.join(label_of(n))
        tokens = rid + ' ' + _words(text)
        # A passive version container can itself have 'update' in its ID.
        # A permission, alternate action or permanent preference vetoes the page.
        if any(p.search(tokens) for p in (AUTH, PRIVATE, _RISK, _CHECKOUT, _UPDATE_EXCLUDE)):
            return None
        notes = re.sub(r'修复(?:了)?(?:部分|若干)?已知(?:问题|缺陷)', '', tokens)
        if RISK.search(re.sub(r'\b(?:update|upgrade|download|new)\b|升级|更新|下载|立即', '', notes)):
            return None
        context |= bool(re.search(r'版本|升级|更新|\b(?:version|update|upgrade)\b', tokens))
    if not context:
        return None
    roles = {}
    for n, item in zip(buttons, items):
        rid = n.get('resource-id')
        if (sum(other.get('resource-id') == rid for other in visible) != 1
                or not re.fullmatch(r'(?:(?:' + re.escape(package) + r':)?id/)?[A-Za-z0-9_]+', rid)):
            return None
        words = set(_words(rid.rsplit('/', 1)[-1]).split())
        labels = [v for v in label_of(n) if not _ICON.fullmatch(v)]
        if not labels or not words & _UPDATE_WORDS:
            return None
        if words & _CLOSE_WORDS and all(_CLOSE_LABEL.fullmatch(s) for s in labels):
            action = 'close'
            residue = words - _UPDATE_WORDS - _CLOSE_WORDS
        elif not words & _CLOSE_WORDS and all(_UPGRADE.fullmatch(s) for s in labels):
            action = 'upgrade'
            residue = words - _UPDATE_WORDS - {'accept'}
        else:
            return None
        if (action == 'close' and len(words & _CLOSE_WORDS) != 1) or any(
                p.search(' '.join(sorted(residue))) for p in
               (AUTH, PRIVATE, _RISK, RISK, _CHECKOUT, _UPDATE_EXCLUDE)):
            return None
        if action in roles:
            return None
        roles[action] = item['key']
    return roles.get('close') if 'upgrade' in roles else None


def dismiss_update(view):
    """Separate from choices so DFS cannot execute it as an ordinary tap."""
    key = getattr(view, '_update_key', None)
    if not key or view.barrier:
        return None
    for item in view.choices:
        if item['key'] == key:
            return dict(item, preparation='dismiss_update', label='关闭升级提示', reason='')
    return None


def _edge_fragments(visible, parents):
    """Recognize a sliver of an unlabelled row icon, never a control or row.

    An Android scroll may expose the first few pixels of an offscreen image.
    Require two complete examples in the very same column and a surviving row
    label. No pixel or app-specific threshold. Keep the raw tree for all actions.
    """
    def rect(node):
        m = re.fullmatch(r'\[([0-9]{1,6}),([0-9]{1,6})\]\[([0-9]{1,6}),([0-9]{1,6})\]',
                         node.get('bounds', ''))
        if m:
            x, y, r, b = map(int, m.groups())
            if x < r and y < b:
                return x, y, r, b

    passive = ('clickable', 'long-clickable', 'checkable', 'checked', 'selected',
               'scrollable', 'focusable', 'focused', 'password')
    live = set(visible)
    complete, edges = Counter(), {}
    for icon in visible:
        if (icon.get('class') != 'android.widget.ImageView' or len(icon)
                or icon.get('enabled') != 'true' or icon.get('displayed') != 'true'
                or any(icon.get(k) != 'false' for k in passive)
                or any(icon.get(k, 'false') != 'false' for k in
                       ('context-clickable', 'accessibility-focused', 'editable', 'dismissable'))
                or any(icon.get(k) for k in ('text', 'content-desc', 'resource-id', 'hint',
                                               'tooltip-text', 'state-description', 'error'))):
            continue
        row = parents.get(icon)
        if row not in live or row[0] is not icon or not any(
                n in live and n.get('class') == 'android.widget.TextView' and label_of(n)
                for n in row):
            continue
        container = parents.get(row)
        while container in live and container.get('scrollable') != 'true':
            container = parents.get(container)
        if container not in live or not container.get('class', '').endswith(
                ('ScrollView', 'RecyclerView', 'ListView')):
            continue
        a, b, c = rect(container), rect(row), rect(icon)
        if not a or not b or not c or not (
                a[0] <= b[0] <= c[0] < c[2] <= b[2] <= a[2] and
                a[1] <= b[1] <= c[1] < c[3] <= b[3] <= a[3]):
            continue
        width, height = c[2]-c[0], c[3]-c[1]
        key = (container, row.get('class'), c[0], c[2])
        if width == height and a[1] < b[1] and b[3] < a[3]:
            complete[key] += 1
        elif (height*4 <= width and height < b[3]-b[1] and
              (a[1] == b[1] == c[1] or a[3] == b[3] == c[3])):
            edges[icon] = key
    return {icon for icon, key in edges.items() if complete[key] >= 2}


def navigation_view(xml, package, front):
    """Only the console's generic explorer uses this policy, including live rechecks."""
    return interpret(xml, package, front, navigation=True)


def interpret(xml, package, front, *, navigation=False):
    return _interpret(xml, package, front, navigation=navigation)


def _interpret(xml, package, front, *, navigation, root=None, taps=None):
    base = _screen(xml, package)
    reason = base.barrier or ('前台已离开目标应用' if front != package else '')
    if reason:
        why = ' '.join(x for x in (reason, base.fault, base.attribution) if x)
        return View('', '', base.title, [], why)
    if root is None:
        root = ET.fromstring(xml)
    visible, parents = [], {}

    def visit(n):
        if n.get('displayed') == 'false':
            return
        if n.get('package') == package:
            visible.append(n)
        for child in n:
            parents[child] = n
            visit(child)
    visit(root)
    live = set(visible)
    labels = [s for n in visible for s in label_of(n)]
    # Keep the original reader for exact replay of archived B-01 observations.
    normalize = _dynamic if navigation else lambda text: TIMER.sub('#', text)
    names = [normalize(x) for x in labels]
    shape = [(n.get('class'), n.get('resource-id'), n.get('clickable'),
              n.get('scrollable')) for n in visible]
    flags = [(n.get('enabled'), n.get('checked'), n.get('selected')) for n in visible]
    headings = [v for n in visible if re.search(r'(?:^|[_/])(?:title|heading|header)$',
                n.get('resource-id', '')) and n.get('clickable') != 'true' for v in label_of(n)]
    static = [normalize(n.get('text')) for n in visible if n.get('text') and
              n.get('clickable') != 'true' and n.get('password') != 'true' and
              'TextView' in n.get('class','')]
    title = (headings or static or names or ['未命名界面'])[0][:80]
    if navigation:
        # Preserve parentage, node ownership of labels and control state. Never
        # rewrite the XML or the raw selector used to locate a live element.
        fragments = _edge_fragments(visible, parents)
        shape = [s for n, s in zip(visible, shape) if n not in fragments]
        flags = [f for n, f in zip(visible, flags) if n not in fragments]
        identity = [n for n in visible if n not in fragments]
        positions = {n: i for i, n in enumerate(identity)}
        shape = [(*s, positions.get(parents.get(n))) for n, s in zip(identity, shape)]
        flags = [(*f, n.get('checkable'), n.get('long-clickable')) for n, f in zip(identity, flags)]
        names = [tuple(normalize(n.get(k, '').strip()) for k in ('text', 'content-desc'))
                 if n.get('password') != 'true' else () for n in identity]
    heading = [normalize(h) for h in headings[:1]]
    page = signature([shape, heading])
    state = signature([page, flags, names])
    combined = ' '.join(labels)
    notice = next((s[:90] for s in labels if NOTICE.search(s)), '')
    auth = any(n.get('password') == 'true' for n in visible) or any(
        AUTH.search(s) for s in headings) or bool(re.search(
        r'请先登录|需要登录|请输入验证码|输入密码|登录后继续|请授予|申请权限|sign in to continue|enter (?:the )?code', combined, re.I))
    if auth:
        return View(page, state, title, [], '登录、验证码或授权界面', notice)

    items = []
    restricted = {n for n in parents if n.get('displayed') != 'false' and
                  (n not in live or _restricted(n, package))} if navigation else set()
    for n in visible:
        tap = n.get('clickable') == 'true'
        scroll = n.get('scrollable') == 'true'
        if not tap and not scroll:
            continue
        kids = [c for c in n.iter() if c in live]
        ancestors = []
        a = n
        while a in parents:
            a = parents[a]
            ancestors.append(a)
        local = list(dict.fromkeys(s for child in kids for s in label_of(child)))
        identifiers = [_words(c.get('resource-id', '').split('/')[-1]) for c in kids]
        rid = identifiers[0]
        tokens = ' '.join(identifiers + [_words(s) for s in local])
        label = (local or [rid or '无标签控件'])[0][:100]
        attrs = {k: n.get(k) for k in ('resource-id', 'class', 'text', 'content-desc')
                 if n.get(k) and n.get('password') != 'true'}
        selector = {'attrs': attrs}
        if local and not label_of(n):
            selector['child'] = local[0]
        blocked = ''
        if n.get('enabled') != 'true' or any(c.get('enabled') == 'false' for c in ancestors):
            blocked = '控件不可用'
        elif any(MUTABLE.search(c.get('class', '')) or c.get('checkable') == 'true' or
                 c.get('password') == 'true' for c in kids + ancestors):
            blocked = '需输入或可能修改选项'
        # A sibling in the same list must not suppress safe navigation elsewhere.
        # Within a single clickable region, child labels cannot waive a veto.
        unsafe_parent = any(c in restricted for c in ancestors)
        if navigation and (unsafe_parent or any(c in restricted for c in n.iter()) or
                           any(a.get('clickable') == 'true' and any(c in restricted for c in a.iter())
                               for a in ancestors)):
            blocked = blocked or '控件或关联区域可能涉及账号、授权或数据变更'
        if tap:
            nav = role(rid)
            if not local and nav in NAV:
                label = nav
            is_back = nav in {'back','navigate up','up','return'} or any(
                _words(v) in {'返回','后退','向上导航','back','navigate up','go back'} for v in local)
            reason = blocked
            if AUTH.search(tokens):
                reason = '受阻 · 登录、验证码或授权'
            elif _RISK.search(tokens) or RISK.search(tokens):
                reason = '风险操作或涉及数据变更'
            elif any(c.get('clickable') == 'true' for c in kids[1:]):
                reason = '容器含多个控件，独立判断子项'
            elif any(c.get('clickable') == 'true' and
                     (_RISK.search(_words(c.get('resource-id', ''))) or
                      RISK.search(' '.join(label_of(c)))) for c in ancestors):
                reason = '上层控件有风险'
            elif is_back:
                reason = '仅用于返回，不作为功能入口'
            elif not reason:
                if navigation and (any(_words(v) in _CATALOG for v in local)
                                   or (not local and nav in _CATALOG)):
                    safe = _catalog_link(n, kids, local, identifiers, ancestors)
                else:
                    safe = (all(_words(v) in NAV for v in local) or navigation_row(kids,local)
                            if local else nav in NAV)
                if not safe or not (attrs or selector.get('child')):
                    reason = '用途不明，未证实为只读导航'
            items.append(dict(kind='back' if is_back else 'tap', label=label, selector=selector, reason=reason))
            if taps is not None:
                # Keep the node binding before deduplication. Later reason
                # updates (including ambiguous locators) affect this same item.
                taps[n] = items[-1]
        if scroll:
            reason = '不可安全滚动' if n.get('enabled') != 'true' or MUTABLE.search(n.get('class','')) else ''
            if unsafe_parent or n in restricted:
                reason = '不可安全滚动'
            if not re.search('ScrollView|RecyclerView|ListView|GridView|LazyColumn', n.get('class','')):
                reason = '滚动控件行为不明'
            item = dict(kind='scroll', label='向下滚动', selector={'attrs': attrs}, reason=reason)
            if navigation:
                # Keep locator ambiguity separate. A lone scrollable match can
                # move to an identically named list in a different panel.
                item['container'] = signature([
                    (c.get('package'), c.get('class'), c.get('resource-id'),
                     c.get('content-desc'), c.get('index'), c.get('enabled'),
                     list(parents[c]).index(c) if c in parents else -1)
                    for c in [n, *ancestors]])
            items.append(item)
    keys = Counter(signature([e['kind'], e['selector']]) for e in items)
    for e in items:
        e['key'] = signature([e['kind'], e['selector']])
        if keys[e['key']] != 1 and not e['reason']:
            e['reason'] = '控件定位不唯一'
    if navigation:
        # Cropping must not merge states whose actions or safety decisions
        # differ. Use every choice before deduplication, with the same narrow
        # countdown normalization as the visible text.
        policy = []
        for item in items:
            selector = item['selector']
            attrs = {k: (_dynamic(v) if k in ('text', 'content-desc') else v)
                     for k, v in selector['attrs'].items()}
            policy.append((item['kind'], attrs, _dynamic(selector.get('child', '')),
                           item.get('container'), item['reason']))
        update_key = _update_control(root, visible, package, items)
        if update_key:
            policy.append(('dismiss_update', update_key))
        state = signature([state, policy])
    view = View(page, state, title, list({e['key']: e for e in items}.values()), '', notice)
    if navigation:
        view._update_key = update_key
        # Split the normalized label pairs without dropping node positions.
        # Keep no extra raw UI content, even for controls omitted by deduplication.
        view._drift_parts = (state, signature([row[-1] for row in shape]),
                             signature(shape), signature(heading), signature(flags),
                             signature([pair[0] for pair in names]),
                             signature([pair[1] for pair in names]), signature(policy))
    return view


def _probe_locations(root, taps):
    """Index actual selector matches, including broader and overlapping locators."""
    parents, index = {}, {}
    for node in root.iter():
        for position, child in enumerate(node):
            parents[child] = (node, position)
        if node.get('clickable') != 'true' or node.get('displayed') == 'false':
            continue
        # A disabled duplicate also vetoes an identity claim. A disabled
        # control may itself repeat, but its original policy excludes navigation.
        for key in ('resource-id', 'class', 'text', 'content-desc'):
            if node.get(key):
                index.setdefault((key, node.get(key)), set()).add(node)
        for child in node.iter():
            if child is not node:
                for key in ('text', 'content-desc'):
                    if child.get(key):
                        index.setdefault(('child', child.get(key)), set()).add(node)

    locations, regions = {}, {}
    counts = Counter(item['key'] for item in taps.values())
    for node, item in taps.items():
        if item['kind'] != 'tap' or counts[item['key']] != 1:
            continue
        selector = item['selector']
        terms = list(selector['attrs'].items())
        if 'child' in selector:
            terms.append(('child', selector['child']))
        matches = sorted((index.get(term, set()) for term in terms), key=len)
        if not matches or set.intersection(*matches) != {node}:
            continue
        # Bind each physical position to its ancestors and full local tree.
        # Any enclosing clickable region can affect the child action's safety.
        cursor = region = node
        path, ancestors = [], []
        while cursor in parents:
            cursor, position = parents[cursor]
            path.append(position)
            ancestors.append((cursor.tag, cursor.attrib))
            if cursor.get('clickable') == 'true':
                region = cursor
        # Many clickable children can share a large clickable parent. Keep
        # one tree per region, even when every child has a distinct locator.
        if region not in regions:
            regions[region] = [(n.tag, n.attrib, len(n)) for n in region.iter()]
        locations[tuple(path)] = (item, ancestors, regions[region])
    return locations


def probe_inventory(sources, package):
    """Return only counts from independent, in-memory launch probes.

    The caller excludes both sides of every screenshot pair. These readings
    never supply a frame, a locator, an action precondition or replay evidence.
    """
    if (type(sources) not in (list, tuple) or not 2 <= len(sources) <= 5
            or type(package) is not str or not package.strip()):
        return None
    first = None
    try:
        for xml in sources:
            if type(xml) not in (str, bytes):
                return None
            root = ET.fromstring(xml)
            if (root.tag != 'hierarchy' or not len(root)
                    or root.get('package', package) != package
                    or any((n is not root and n.get('package') != package)
                           or (n.text or '').strip() or (n.tail or '').strip() for n in root.iter())):
                return None
            taps = {}
            view = _interpret(xml, package, package, navigation=True, root=root, taps=taps)
            if view.barrier or not view.page or not view.state:
                return None
            count = sum(item['kind'] == 'tap' for item in taps.values())
            if count > 10_000:
                return None
            if first is None:
                first, controls = view, count
                repeated = _probe_locations(root, taps)
            else:
                if (first.page != view.page or
                        set(drift_categories(first, view)) - {'text', 'description', 'policy'}):
                    return None
                current = _probe_locations(root, taps)
                repeated = {p: row for p, row in repeated.items() if current.get(p) == row}
        return dict(reads=len(sources), controls=controls, repeated=len(repeated),
                    navigable=sum(not item['reason'] for item, _, _ in repeated.values()))
    except Exception:
        # Diagnostics must never propagate UI content or replace the failure.
        return None
