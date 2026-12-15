"""Re-evaluate paired UI captures without touching the device or modifying prior verdicts."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import struct
import sys
import xml.etree.ElementTree as ET

from .audit import _png
from .port import (HOST, PROBE, LABEL, NAME, _complete_rows, probe, Blocked, nodes, one,
                   picker, picker_rows, check)


def _host_nodes(path):
    image = path.with_suffix('.png')
    check(path.suffix == '.xml' and not path.is_symlink() and not image.is_symlink(), '原件类型异常')
    _png(image.read_bytes())
    raw = path.read_bytes()
    check(b'<!DOCTYPE' not in raw, '无效的界面结构')
    tree = ET.fromstring(raw)
    check(tree.tag == 'hierarchy' and not any(
          n.get('displayed') != 'false' and n.get('package') not in
          (None, '', HOST, 'com.android.systemui') for n in tree.iter()), '存在外部窗口')
    return nodes(raw.decode())


def inspect(path, kind):
    check(kind in ('picker', 'search'), '不支持的单帧核对')
    ns = _host_nodes(path)
    if kind == 'picker':
        picker(ns)
        count = picker_rows(ns)
        check(count > 0, '缺少完整可见应用行')
        return dict(view='picker', complete_rows=count)
    field = one(n for n in ns if n.get('resource-id') == HOST + ':id/et_search_keyword')
    check(field.get('class') == 'android.widget.EditText' and field.get('password') == 'false'
          and field.get('enabled') == 'true', '未确认搜索框')
    one(n for n in ns if n.get('resource-id') == HOST + ':id/iv_btn_search_back')
    status = 'empty' if field.get('text') == '' else 'unknown'
    if field.get('text') and field.get('text') == field.get('hint'):
        status = 'hint_ambiguous'
    return dict(view='search', initial_value=status, focus=field.get('focused') == 'true')


def _visible_names(path, label):
    ns = _host_nodes(path)
    picker(ns)
    rows = _complete_rows(ns)
    live = set(ns)
    names = [one(n for n in row.iter() if n in live and n.get('resource-id') == NAME)
             for row in rows]
    check(names and all(n.get('class') == 'android.widget.TextView' and
          n.get('text', '').strip() for n in names), '应用行缺少名称')
    check(all(n in names for n in ns if n.get('resource-id') == NAME or
              n.get('text', '').strip() == label), '存在不完整或列表外的同名项')
    return Counter(n.get('text').strip() for n in names)


def picker_delta(paths, suffix=None):
    """Only diagnose two visible lists. Never provide an action or a selector."""
    check(len(paths) == 2, '需要安装前和安装后两份选择页')
    check(suffix is None or re.fullmatch('[0-9A-F]{8}', suffix), '轮次标签格式不符')
    label = LABEL if suffix is None else LABEL + ' ' + suffix
    before, after = (_visible_names(p, label) for p in paths)
    return dict(rows_before=before.total(), rows_after=after.total(),
                candidates_before=before[label], candidates_after=after[label],
                prior_rows_preserved=not bool(before - after),
                single_addition=not before[label] and after == before + Counter({label: 1}))


def _snapshot(path, *, original, saved):
    image = path.with_suffix('.png')
    check(path.suffix == '.xml' and all(p.is_file() and not p.is_symlink()
                                       for p in (path, image)), '缺少原件')
    _png(image.read_bytes())
    raw = path.read_text(encoding='utf-8')
    check('<!DOCTYPE' not in raw, '无效结构')
    tree = ET.fromstring(raw)
    allowed = (PROBE,) if original else (PROBE, HOST)
    check(tree.tag == 'hierarchy' and all(
        n.get('package') in (None, '', *allowed) for n in tree.iter()), '外部窗口')
    ns = nodes(raw)
    process, marker = probe(ns)
    fields = {}
    for key, cls in (('marker', 'TextView'), ('process_id', 'TextView'), ('status', 'TextView'),
                     ('input', 'EditText'), ('save', 'Button')):
        rid = PROBE + ':id/' + key
        n = one(n for n in ns if n.get('resource-id') == rid)
        check(n.get('class') == 'android.widget.' + cls and n.get('displayed') == 'true'
              and sum(x.get('resource-id') == rid for x in tree.iter()) == 1, '字段冲突')
        fields[key] = n
    check(len({n.get('package') for n in fields.values()}) == 1 and
          any(all(n in list(parent) for n in fields.values()) for parent in ns),
          '字段不属于同一布局')
    check(fields['status'].get('text') == ('SAVED' if saved else 'READY') and
          fields['input'].get('text') == (marker if saved else '') and
          fields['save'].get('text') == 'Save' and
          fields['save'].get('enabled') == ('true' if marker == 'EMPTY' else 'false'), '状态冲突')
    return process, marker


def markers(paths):
    """Only compare five local pairs. A new process cannot prove a stop action."""
    check(len(paths) == 5 and len({p.resolve() for p in paths}) == 5, '需要五对独立原件')
    # A hard link under a different basename still points to the same capture.
    originals = [p.with_suffix(ext).stat() for p in paths for ext in ('.xml', '.png')]
    check(len({(s.st_dev, s.st_ino) for s in originals}) == 10, '原件被复用')
    before, opened, saved, after, reopened = [
        _snapshot(p, original=i in (0, 3), saved=i == 2) for i, p in enumerate(paths)]
    check(before[1] == after[1] == opened[1] == 'EMPTY' and
          opened[0] == saved[0] != reopened[0] and saved[1] == reopened[1] != 'EMPTY' and
          {before[0], after[0]}.isdisjoint({opened[0], reopened[0]}), '隔离或重开状态不符')


def _marker_command(args):
    try:
        markers([Path(arg) for arg in args])
        consistent = True
    except (OSError, Blocked, ValueError, RuntimeError, ET.ParseError, struct.error,
            LookupError, RecursionError):
        consistent = False
    print(json.dumps(dict(local_pairs_consistent=consistent, stop_action_proven=False)))
    return 0 if consistent else 2


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    # Handle even invalid paths without argparse echoing private input.
    if argv and argv[0] == 'markers':
        return _marker_command(argv[1:])
    parser = argparse.ArgumentParser(description="离线复核真机页面结构，不计入入口覆盖或全链路通过")
    parser.add_argument('kind', choices=['picker', 'search', 'delta', 'markers'],
                        help='delta 对比安装前后可见行。markers 核对五对本地原件，不能证明停止操作')
    parser.add_argument('captures', type=Path, nargs='+')
    parser.add_argument('--label-suffix', help='仅 delta 使用，匹配本次构建的八位标签')
    args = parser.parse_args(argv)
    if args.label_suffix is not None and args.kind != 'delta':
        return 2
    if args.kind == 'markers':
        return _marker_command(args.captures)
    try:
        if args.kind == 'delta':
            result = picker_delta(args.captures, args.label_suffix)
            print(json.dumps(result))
            return 0 if result['single_addition'] else 2
        results = [inspect(p, args.kind) for p in args.captures]
        print(json.dumps(dict(kind=args.kind, observations=results)))
        return 0
    except (OSError, Blocked, ValueError, RuntimeError, ET.ParseError):
        print('原件缺失、不可读或页面判据不满足。', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
