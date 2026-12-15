"""Second pass over the local camera roll and observed business facts, without device I/O."""
import json
import struct
import zlib
from . import lifecycle
from .port import HOST, PROBE, home, nodes, owned_row, picker, fixture_row, option_field
from ..blind.common import require, sha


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


def verify_queue(folder, payload):
    def read(name):
        return json.loads(_get(folder, name))
    index, frames, sessions = read('evidence.json'), read('frames.json'), read('sessions.json')
    require(payload['target'] == HOST and len(sessions) == 2, '目标或会话数不符')
    require(sha(_get(folder,'program.json')) == index['program_sha256'], '执行计划变化')
    expected_names = {f'frame-{i+1:05d}' for i in range(len(frames))}
    for ext in ('xml','png'):
        require({p.stem for p in folder.glob('*.'+ext)} == expected_names, '原件数量异常')
    aliases = [s['alias'] for s in sessions]
    lookup = {}
    stage = 0
    for i, frame in enumerate(frames, 1):
        name = frame['name']
        require(name == f'frame-{i:05d}' and frame['front'] in (HOST,PROBE), '设备帧不符')
        if frame['session'] == aliases[1]:
            stage = 1
        require(frame['session'] == aliases[stage], '会话交错')
        for ext in ('xml','png'):
            data = _get(folder,name+'.'+ext)
            require(sha(data) == frame[ext], '原件摘要不符')
            if ext == 'png':
                _png(data)
            else:
                import xml.etree.ElementTree as ET
                require(b'<!DOCTYPE' not in data and ET.fromstring(data).tag == 'hierarchy', '无效层级原件')
        lookup[name] = frame
    for binding in index['bindings']:
        for side in ('before','after'):
            proof = binding[side]
            frame = lookup[proof['name']]
            require(frame['session'] == binding['session'] and proof.items() <= frame.items(), '帧归属异常')

    rows = {row['id']:row for row in payload['cases']}
    inventories = []
    for phase, session in zip(('first','replay'), sessions):
        token = session['token']
        require(session['stage']==phase and session['cleanup']=='confirmed', '会话清理未确认')
        trace = read(phase+'/observations.json')
        require([x['op'] for x in trace] == list(lifecycle.OPS), '观察回执不全')

        class Recorded:
            def perform(self, op, current):
                require(current == token, '复测标记变化')
                return trace[lifecycle.OPS.index(op)]
        port = Recorded()
        port.session = session['alias']
        checked = lifecycle.run(port, token)
        for result in checked:
            actual = rows[result['id']]
            require(result['first'] == actual[phase] and result['expected']==actual['expected'] and
                    result['steps']==actual['steps'] and result['first']['passed'], '观察结果与业务断言冲突')
        def xml(name):
            return nodes(_get(folder,name+'.xml').decode())
        def after(key, package=HOST):
            name = rows[key][phase]['after']['name']
            require(lookup[name]['front']==package, '夹具与分身前台混淆')
            return xml(name)
        picker(after('L02'))
        # L03 ends at options. Recheck the picker frame immediately preceding
        # selection, including when the transient search was cleared first.
        selected = rows['L03'][phase]
        position = int(selected['after']['name'].split('-')[1]) - 2
        prior = frames[position]
        require(prior['session'] == session['alias'] and prior['front'] == HOST and
                selected['before']['name'] <= prior['name'] < selected['after']['name'],
                '选择应用缺少同会话操作前帧')
        fixture_row(xml(prior['name']))
        option_field(after('L03'))
        option_field(xml(rows['L04'][phase]['before']['name']))
        before = home(after('L01'))
        inventories.append(before)
        require(token not in before and home(after('L11'))==before, '清理没有恢复基线')
        for step in ('L04','L05','L08'):
            require(home(after(step)) == sorted(before+[token]), '分身清单与新增项不符')
        for step in ('L06','L07','L10'):
            after(step)
        after('L09', PROBE)
        restart = rows['L10'][phase]
        stopped = False
        for name, frame in lookup.items():
            if restart['before']['name'] < name < restart['after']['name'] and frame['front']==HOST:
                try:
                    row = owned_row(xml(name),token,before)
                except lifecycle.Blocked:
                    continue
                if any(n.get('text') in ('已停止','未运行') for n in row):
                    stopped = True
        require(stopped, '缺少测试分身停止的中间帧')
    require(inventories[0] == inventories[1], '复测前基线变化')
