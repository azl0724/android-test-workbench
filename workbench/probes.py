"""Plan a repeatable shelf-persistence check from an observed Android navigation graph."""

from collections import defaultdict
from copy import deepcopy
import re


_DETAILS = {"details", "detail", "book details", "view details", "详情", "详细信息",
            "查看详情", "图书详情", "书籍详情"}
_LIBRARY = {"library", "my library", "my books", "bookshelf", "book shelf", "favorites",
            "favourites", "书架", "我的书架", "书库", "我的书库", "收藏夹", "我的收藏"}
_SAVE = {"save to library", "add to library", "add to bookshelf", "add to favorites",
         "add to favourites", "收藏", "加入书架", "添加到书架", "加入我的书架", "收藏本书"}
_SECTION = {"browse", "catalog", "catalogue", "categories", "book list", "list",
            "目录", "分类", "浏览", "列表", "图书列表"}


class _Uncertain(Exception):
    """The observed UI does not support a unique replayable scenario."""


def _word(label):
    return label.casefold() if isinstance(label, str) else ""


def _one(items, reason):
    choices = list(items)
    if len(choices) != 1:
        raise _Uncertain(reason)
    return choices[0]


def _action(row, previous_path, words):
    path = row.get("path")
    if not isinstance(path, list) or path[:-1] != previous_path or len(path) != len(previous_path) + 1:
        raise _Uncertain("入口路径与已记录的页面不一致")
    tap = path[-1].get("tap", {})
    if len(tap) != 1:
        raise _Uncertain("入口缺少唯一的点击目标")
    by, value = next(iter(tap.items()))
    if not isinstance(value, str) or not value.strip() or _word(row.get("label")) not in words:
        raise _Uncertain("入口文字无法识别")
    if by in {"text", "desc"} and _word(value) == _word(row["label"]):
        return deepcopy(path[-1])
    if by == "id" and re.fullmatch(r"(?:[\w.]+:)?id/[a-zA-Z_][a-zA-Z_0-9]*", value):
        return deepcopy(path[-1])
    raise _Uncertain("缺少可重复定位该入口的文字、描述或资源 ID")


def _canonical_path(start, end, pages, rows):
    """Use the route we actually explored; allow only stable labeled navigation."""
    route = pages[end]["path"]
    here = start
    actions = []
    for index, step in enumerate(route):
        allowed = _DETAILS if index == len(route) - 1 else _SECTION
        candidates = [r for r in rows[here] if _word(r.get("label")) in allowed]
        row = _one(candidates, "到详情页的导航缺失或有多个候选入口")
        if row.get("status") != "explored" or row.get("target") not in pages:
            raise _Uncertain("到详情页的导航尚未验证")
        actual = _action(row, actions, allowed)
        if actual != step:
            raise _Uncertain("实际导航与详情页路径不一致")
        actions.append(actual)
        here = row["target"]
    if not actions or here != end:
        raise _Uncertain("详情页需要独立的已验证导航入口")
    return actions


def _library_edge(source, pages, rows):
    edge = _one((r for r in rows[source] if _word(r.get("label")) in _LIBRARY),
                "书架入口缺失或存在多个相似入口")
    if edge.get("status") != "explored" or edge.get("target") not in pages:
        raise _Uncertain("尚未验证书架入口能够打开")
    return edge["target"], _action(edge, pages[source]["path"], _LIBRARY)


def _shelf_anchor(exploration, shelf, pages, rows):
    # The detail page itself already contains the book title. A separate shelf
    # marker prevents a tap that leaves that detail page unchanged from passing.
    for suggested in exploration.get("suggested_rules", []):
        steps = suggested.get("steps", [])
        if steps and steps[:-1] == pages[shelf]["path"]:
            anchor = steps[-1].get("expect", {})
            if len(anchor) == 1 and _word(next(iter(anchor.values()))) in _LIBRARY:
                return deepcopy(anchor)
    title = pages[shelf].get("title")
    other_labels = {_word(p.get("title")) for key, p in pages.items() if key != shelf}
    other_labels.update(_word(row.get("label")) for key, group in rows.items() if key != shelf for row in group)
    if _word(title) in _LIBRARY and _word(title) not in other_labels:
        return {"text": title}
    raise _Uncertain("缺少可区分书架与详情页的稳定书架标签")


def library_probe(exploration, title):
    """Return a normal rule and an empty reason, or (None, a planning constraint)."""
    if (not isinstance(title, str) or not title or title != title.strip() or len(title) > 160
            or not title.isprintable() or _word(title) in _DETAILS | _LIBRARY | _SAVE | _SECTION):
        return None, "请提供详情页和书架中都能精确匹配的书名"
    try:
        pages = {page["id"]: page for page in exploration["pages"]}
        if len(pages) != len(exploration["pages"]):
            raise _Uncertain("页面标识重复")
        start = _one((key for key, p in pages.items() if p.get("path") == []), "未识别唯一的启动首页")
        rows = defaultdict(list)
        for row in exploration["coverage"]:
            rows[row["page"]].append(row)
        candidates = [r for group in rows.values() for r in group if _word(r.get("label")) in _SAVE]
        save = _one(candidates, "缺少唯一且明确的收藏或加入书架入口")
        detail = save["page"]
        if (detail not in pages or detail == start or save.get("status") != "blocked"
                or save.get("leaf_action_label") != save["label"]):
            raise _Uncertain("收藏控件缺少独立、已启用且语义唯一的操作标签")
        save_step = _action(save, pages[detail]["path"], _SAVE)
        if "id" in save_step["tap"]:
            # Even if the same ID is later rebound to a different action, only
            # the original label remains eligible for this opted-in mutation.
            if not save.get("leaf_action_selector"):
                raise _Uncertain("收藏入口缺少可复核的文字或无障碍描述")
            save_step = {"tap": deepcopy(save["leaf_action_selector"])}
            by, label = next(iter(save_step["tap"].items()))
            if by not in {"text", "desc"} or label != save["leaf_action_label"]:
                raise _Uncertain("收藏入口的可见标签与定位器不符")
        opening = _canonical_path(start, detail, pages, rows)
        shelf, home_to_shelf = _library_edge(start, pages, rows)
        after_save, detail_to_shelf = _library_edge(detail, pages, rows)
        if shelf != after_save or shelf in {start, detail}:
            raise _Uncertain("首页与详情页的入口未指向同一独立书架")
        identity = _shelf_anchor(exploration, shelf, pages, rows)
        verify = [{"require": identity}, {"expect": {"text": title}}]
        rule = {"id": "auto.library-persistence", "name": f"重启后书架仍含《{title}》",
                "steps": [*opening, {"require": {"text": title}}, save_step, detail_to_shelf,
                          *verify, {"restart": True}, home_to_shelf, *deepcopy(verify)]}
        return rule, ""
    except _Uncertain as error:
        return None, str(error)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return None, "探索记录缺少规划所需的页面、路径或入口信息"
