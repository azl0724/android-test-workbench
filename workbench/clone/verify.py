"""Offline evidence consistency. The queue, not this parser, establishes device origin."""
import json
from pathlib import Path
import re
import struct
import sys
import xml.etree.ElementTree as ET
import zlib
from ..blind.common import sha, require
from . import report


def plan(cases):
    return [{k: row[k] for k in ('id', 'steps', 'expected')} for row in cases]


def _get(folder, name):
    path = folder / name
    require(not path.is_symlink() and path.is_file(), '缺件')
    return path.read_bytes()


def _png(raw):
    require(raw.startswith(b'\x89PNG\r\n\x1a\n'), 'PNG 格式')
    i, tags = 8, []
    while i < len(raw):
        size, tag = struct.unpack('>I4s', raw[i:i+8])
        end = i + 8 + size
        require(end + 4 <= len(raw) and
                zlib.crc32(raw[i+4:end]) == int.from_bytes(raw[end:end+4], 'big'), 'PNG 校验')
        if tag == b'IHDR':
            require(not tags and size == 13 and min(struct.unpack('>II', raw[i+8:i+16])) > 0, 'PNG 尺寸')
        tags.append(tag)
        i = end + 4
        if tag == b'IEND':
            require(size == 0 and i == len(raw), 'PNG 结尾')
    require(tags and tags[0] == b'IHDR' and tags[-1] == b'IEND' and b'IDAT' in tags, 'PNG 缺块')


def _check(folder):
    def read(name):
        return json.loads(_get(folder, name))
    payload = read('cases.json')
    report.validate(payload)
    rows = payload['cases']
    sessions = read('sessions.json')
    index = read('evidence.json')
    raw = _get(folder, 'frozen.json')
    require(sha(raw) == index['plan_sha256'] and json.loads(raw) == plan(rows), '用例与封存预期不符')
    aliases = [s['alias'] for s in sessions]
    require(len(aliases) == len(set(aliases)) == len({s['token'] for s in sessions}) == 2
            and all(s['cleanup'] == 'confirmed' and s['alias'] and
                    re.fullmatch('ATW[0-9a-f]{16}', s['token']) for s in sessions), '会话不独立或清理未确认')
    old = {r['id'] for r in rows if r['id'].startswith('F')}
    baseline = report.CONTRACT['baseline']
    require(len(old) == len(index['baseline_ids']) == baseline['tap'] and old == set(index['baseline_ids'])
            and set(baseline['verified'] + baseline['unverified']['no_observable_change']) <= old, '历史入口不全')
    require({r['id'] for r in rows if r['id'].startswith('L')} == report.CHAIN, '业务步骤不全')
    order = sorted(report.CHAIN)
    require([r['id'] for r in rows if r['id'] in report.CHAIN] == order, '链路顺序错误')
    for alias in aliases:
        require([r['id'] for r in index['bindings'] if r['session'] == alias and r['id'] in report.CHAIN]
                == [r['id'] for r in rows if r['id'] in report.CHAIN and
                    r[('first','replay')[aliases.index(alias)]] is not None], '回执与链路次序不符')
    receipts = {(b['session'], b['id']): b for b in index['bindings']}
    require(len(receipts) == len(index['bindings']), '重复回执')
    frames, uses = {}, {}
    for row in rows:
        for stage, alias in zip(('first', 'replay'), aliases):
            obs = row[stage]
            if obs is None:
                continue
            require(obs['session'] == alias, '会话不对应')
            binding = receipts.pop((alias, row['id']))
            def sequence(side):
                m = re.fullmatch('frame-([0-9]{4,})', obs[side]['name'])
                require(m, '帧编号')
                return int(m[1])
            require(sequence('before') < sequence('after'), '帧顺序')
            for side in ('before','after'):
                proof = obs[side]
                name = proof['name']
                require(binding[side] == proof, '步骤与帧不符')
                category = 'L' if row['id'].startswith('L') else 'entry'
                last = uses.get((category, name))
                if last:
                    require(last[1] == 'after' and side == 'before' and
                            (category != 'L' or int(row['id'][1:]) == int(last[0][1:]) + 1),
                            '无关步骤复用证据')
                uses[category, name] = row['id'], side
                if name in frames:
                    require(frames[name] == (alias, proof), '跨会话复用帧')
                    continue
                xml = _get(folder, name + '.xml')
                image = _get(folder, name + '.png')
                require(sha(xml) == proof['xml'] and sha(image) == proof['png'], '摘要不符')
                require(b'<!DOCTYPE' not in xml and ET.fromstring(xml).tag == 'hierarchy', '层级无效')
                _png(image)
                frames[name] = (alias, proof)
    require(not receipts, '多余回执')
    if any(r['status'] == 'failed' for r in rows):
        return 1
    if any(r['status'] != 'verified' for r in rows if r['id'] in report.CHAIN):
        return 2
    chain = {r['id']: r for r in rows if r['id'] in report.CHAIN}
    for stage, session in zip(('first','replay'), sessions):
        def field(step, name):
            filename = chain[step][stage]['after']['name'] + '.xml'
            root = ET.fromstring(_get(folder, filename))
            values = [n.get('text') for n in root.iter()
                      if n.get('resource-id') == 'dev.workbench.fixture.cloneprobe:id/' + name
                      and n.get('package') in ('dev.workbench.fixture.cloneprobe', report.CONTRACT['target']['package'])
                      and n.get('class') == 'android.widget.TextView' and n.get('displayed') != 'false']
            require(len(values) == 1, '缺少唯一夹具字段')
            return values[0]
        for step in ('L06','L07','L09','L10'):
            expected = 'EMPTY' if step in ('L06','L09') else session['token']
            require(field(step, 'marker') == expected, '隔离或写入证据矛盾')
        opened, saved, restarted = [field(k, 'process_id') for k in ('L06','L07','L10')]
        require(opened == saved != restarted and
                all(re.fullmatch('[0-9a-f]{32}', p) for p in (saved, restarted)), '重开证据矛盾')
    return 0 if payload['coverage']['baseline_executed'] > baseline['executed'] else 2


def verify(folder: Path) -> int:
    try:
        return _check(Path(folder))
    except (OSError, ValueError, RuntimeError, TypeError, LookupError, AttributeError, ET.ParseError, struct.error):
        return 2


def main(folder):
    try:
        from .audit import verify_queue
        payload = report.verify_exports(folder)
        code = verify(folder)
        if code == 0:
            verify_queue(folder, payload)
        return code
    except Exception:
        return 2


if __name__ == '__main__':
    sys.exit(main(Path(sys.argv[1])) if len(sys.argv) == 2 else 2)
