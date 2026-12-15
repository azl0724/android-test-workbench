"""Re-evaluate paired UI captures without touching the device or modifying prior verdicts."""
import argparse
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

from .audit import _png
from .port import HOST, Blocked, nodes, one, picker, picker_rows, check


def inspect(path, kind):
    image = path.with_suffix('.png')
    check(path.suffix == '.xml' and not path.is_symlink() and not image.is_symlink(), '原件类型异常')
    _png(image.read_bytes())
    raw = path.read_bytes()
    check(b'<!DOCTYPE' not in raw, '无效的界面结构')
    tree = ET.fromstring(raw)
    check(tree.tag == 'hierarchy' and not any(
          n.get('displayed') != 'false' and n.get('package') not in
          (None, '', HOST, 'com.android.systemui') for n in tree.iter()), '存在外部窗口')
    ns = nodes(raw.decode())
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


def main(argv=None):
    parser = argparse.ArgumentParser(description="离线复核真机页面结构，不计入入口覆盖或全链路通过")
    parser.add_argument('kind', choices=['picker', 'search'])
    parser.add_argument('captures', type=Path, nargs='+')
    args = parser.parse_args(argv)
    try:
        results = [inspect(p, args.kind) for p in args.captures]
        print(json.dumps(dict(kind=args.kind, observations=results)))
        return 0
    except (OSError, Blocked, ValueError, RuntimeError, ET.ParseError):
        print('原件缺失、不可读或页面判据不满足。', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
