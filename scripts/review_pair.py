"""Read-only spot check for 7c1e36f, successful console pair and Mac client receipt.

Run on a quiescent task directory with Python 3.12 -I -B -S review_pair.py TASK_DIR.
Exit 0 means local evidence agreed. Exit 2 means missing, invalid or unsupported.
No network, device, subprocess, project imports or writes. Hashes bind local files.
XML establishes displayed values. PNG structure and distinct samples are checked
without OCR. Package removal, device identity, tool count and client model choice
are local records. Neither the APK nor the raw client event stream is in this
directory. This cannot authenticate the device, server, billing or a rewritten set.
"""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET
import zlib

REV = '7c1e36ff6d025e397e2c1ff8ff64003d5d498f87'
VERSION = '0.2.0-preview.3'
# SHA-256 of the canonical console file manifest, L01-L11 plan and exact
# anonymous all-passed prompt and fact object, independently derived at REV.
CONSOLE = 'c63beed8b82762b38c446c5a221455d3168fd6dc9241d122afba4bfe7eb5e876'
PLAN = '7eaf72bfb3e61f45df61d7fdda1da6bca8d5877bc2ec61ec83408b9ac3de2d52'
PROMPT = '305e7ed0736fc49b2b40586b14429816f818853f50a3a6c68f063e89395c6f7f'
FACTS = '9f2aaa016c0190a496aea308402df5912cd5018903b389444509f287ed772bef'
HOST, PROBE = 'com.pengyou.cloneapp', 'dev.workbench.fixture.cloneprobe'
H, P = HOST + ':id/', PROBE + ':id/'
STAGES = ('first', 'replay')
IDS = [f'L{i:02}' for i in range(1, 12)]
OPS = 'home add select create visible launch write back isolation restart cleanup'.split()
OUT = dict(version=VERSION, revision=REV, business=False, deputy=False, gate='directory')


def check(ok):
    if not ok:
        raise ValueError


def digest(data):
    return sha256(data).hexdigest()


def raw(path):
    check(not path.is_symlink() and path.is_file() and path.stat().st_nlink == 1)
    check(0 < path.stat().st_size <= 32 << 20)
    return path.read_bytes()


def unique(items):
    result = dict(items)
    check(len(items) == len(result))
    return result


def read(path):
    return json.loads(raw(path), object_pairs_hook=unique)


def time(value):
    t = datetime.fromisoformat(value)
    check(t.utcoffset() is not None)
    return t


def same(a, b, fields):
    check(all(a[k] == b[k] for k in fields.split()))


def png(data):
    check(data.startswith(b'\x89PNG\r\n\x1a\n'))
    pos, tags, payload = 8, [], sha256()
    while pos < len(data):
        size = int.from_bytes(data[pos:pos+4], 'big')
        end = pos + size + 8
        tag = data[pos+4:pos+8]
        check(end + 4 <= len(data) and zlib.crc32(data[pos+4:end])
              == int.from_bytes(data[end:end+4], 'big'))
        if tag == b'IHDR':
            check(not tags and size == 13)
            for start in (pos + 8, pos + 12):
                check(240 <= int.from_bytes(data[start:start+4], 'big') <= 8192)
        if tag == b'IDAT':
            payload.update(data[pos+8:end])
        if tag == b'IEND':
            check(size == 0 and end + 4 == len(data))
        tags.append(tag)
        pos = end + 4
    check(tags[0] == b'IHDR' and tags[-1] == b'IEND' and payload.digest() != sha256().digest())
    return payload.digest()  # Changing ancillary metadata cannot create a fresh sample.


def visible(root):
    if root.get('displayed') != 'false':
        if root.get('package'):
            check(root.get('package') in (HOST, PROBE) and root.get('password') != 'true')
            yield root
        for child in root:
            yield from visible(child)


def frames(root, records):
    expected = [f'frame-{i+1:05d}' for i in range(len(records))]
    for ext in ('png', 'xml'):
        check(sorted(p.stem for p in root.glob('*.' + ext)) == expected)
    result = {}
    for name, f in zip(expected, records):
        check(f['name'] == name and f['front'] in (HOST, PROBE))
        image, tree = raw(root/(name+'.png')), raw(root/(name+'.xml'))
        check(digest(image) == f['png'] and digest(tree) == f['xml'])
        f['_image'] = png(image)
        check(b'<!DOCTYPE' not in tree.upper())
        xml = ET.fromstring(tree.decode('utf-8'))
        check(xml.tag == 'hierarchy')
        result[name] = list(visible(xml))
        check(result[name])
    return result


def element(nodes, rid):
    item, = (n for n in nodes if n.get('resource-id') == rid)
    return item


def probe(nodes, marker='EMPTY', status='READY', entered=''):
    fields = [element(nodes, P+k) for k in ('process_id', 'marker', 'status', 'input', 'save', 'clear_marker')]
    check(len({n.get('package') for n in fields}) == 1 and
          any(all(n in list(parent) for n in fields) for parent in nodes))
    pid = fields[0].get('text')
    check(re.fullmatch('[a-f0-9]{32}', pid))
    check([n.get('text') for n in fields[1:4]] == [marker, status, entered])
    return pid


def inventory(nodes):
    check(all(n.get('package') == HOST and n.get('scrollable') != 'true' for n in nodes))
    names = [n.get('text') for n in nodes if n.get('resource-id') == H+'tv_name']
    check(all(names) and len(set(names)) == len(names))
    return sorted(names)


def card(nodes, label, button):
    row, = (n for n in nodes if n.get('resource-id') == H+'ll_main'
            and any(x.get('resource-id') == H+'tv_name' and x.get('text') == label for x in n.iter()))
    check(element(row.iter(), H+'tv_name').get('text') == label)
    control = element(row.iter(), H+button)
    check(control in nodes and control.get('clickable') == control.get('enabled') == 'true')
    return control


def actions(events, moments, start, end):
    # Account for every recorded action. Picker scroll counts and task-menu
    # dismissal vary on this build. The first marker is followed by Save.
    sequence = ' '.join(e['action'] for e in events)
    check(re.fullmatch(
        r'activate tap tap back(?: back)? tap(?: scroll)* back activate activate '
        r'tap(?: scroll)* back tap(?: scroll)* select create open_clone marker tap '
        r'back activate activate tap tap stop back(?: back)? open_clone marker '
        r'clear_marker back long_press delete confirm_delete tap tap back(?: back)? activate activate',
        sequence))
    expected = [
        ('select', 'preselect', 'selected'), ('create', 'options', 'created'),
        ('open_clone', 'created', 'opened'), ('marker', 'opened', 'entered'),
        ('tap', 'entered', 'saved'), ('stop', 'running', 'stopped'),
        ('open_clone', 'stopped', 'reopened'), ('marker', 'reopened', 'clear_input'),
        ('clear_marker', 'clear_input', 'cleared'), ('long_press', 'delete_row', 'delete_menu'),
        ('delete', 'delete_menu', 'delete_dialog'), ('confirm_delete', 'delete_dialog', 'removed')]
    cursor, last = 0, start
    for event in events:
        kind = event['action']
        sent, done = time(event['sent_at']), time(event['ended_at'])
        check(event['acknowledged'] is True and last <= sent <= done <= end)
        last = done
        if cursor not in (4, 10, 11) and kind in ('activate', 'back', 'tap', 'scroll'):
            continue
        action, left, right = expected[cursor]
        check(kind == action and moments[left] <= sent <= done <= moments[right])
        cursor += 1
    check(cursor == len(expected))


def round_check(folder, session, rows, records, xml, bindings, start, closed):
    stage, alias, token = session['stage'], session['alias'], session['token']
    check(re.fullmatch('ATW[a-f0-9]{16}', token) and re.fullmatch('[a-f0-9]{18}', alias))
    sequence = {r['name']: r for r in records}
    check(records and all(r['session'] == alias for r in records))
    dates = [start] + [time(r['at']) for r in records] + [closed]
    check(dates == sorted(dates))

    def number(proof):
        record = sequence[proof['name']]
        check(proof == {k: record[k] for k in ('name', 'xml', 'png')})
        return int(proof['name'][6:])

    OUT['gate'] = stage + '_steps'
    chain, trace = read(folder/'chain.json'), read(folder/'observations.json')
    check(len(chain) == 11 and [o['op'] for o in trace] == OPS)
    points = read(folder/'witnesses.json')
    groups = ('baseline initial_tasks original', '', 'preselect selected', 'options created',
              '', 'opened', 'saved', '', 'isolated', 'running stopped reopened',
              'clear_input cleared delete_row delete_menu delete_dialog removed final_tasks final_original final_home')
    ranges = []
    previous = int(records[0]['name'][6:]) - 1
    for row, case, obs, group in zip(rows, chain, trace, groups):
        item = row[stage]
        check(case['id'] == row['id'] and case['first'] == item and item['passed'] is True)
        check(item['session'] == alias and obs['facts']['safe'] is True and not obs['facts'].get('blocked'))
        same(item, obs, 'before after')
        bindings.append(dict(id=row['id'], session=alias, before=item['before'], after=item['after']))
        a, b = number(item['before']), number(item['after'])
        check(a == previous + 1 and b > a)
        previous = b
        ranges.append([a, b])
        keys = group.split()
        positions = [number(points[k]) for k in keys]
        check(positions == sorted(set(positions)) and all(a <= n <= b for n in positions))
        if keys and keys[-1] != 'original':
            check(positions[-1] == b)
    check(previous == int(records[-1]['name'][6:]))
    # Derive the unsaved input frame separately from the saved state.
    check(ranges[6][1] - ranges[6][0] == 2)
    names = {k: points[k]['name'] for group in groups for k in group.split()}
    names['entered'] = f"frame-{ranges[6][0]+1:05d}"
    samples = {k: xml[name] for k, name in names.items()}
    original_keys = ('original', 'isolated', 'final_original')
    for key, name in names.items():
        check(sequence[name]['front'] == (PROBE if key in original_keys else HOST))

    OUT['gate'] = stage + '_process'
    original = set()
    for k in original_keys:
        check(all(n.get('package') == PROBE for n in samples[k]))
        original.add(probe(samples[k]))
    old = probe(samples['opened'])
    check(old == probe(samples['entered'], entered=token) == probe(samples['saved'], token, 'SAVED', token))
    new = probe(samples['reopened'], token)
    check(new == probe(samples['clear_input'], token, entered=token) == probe(samples['cleared'], status='CLEARED'))
    check(old != new and original.isdisjoint({old, new}))
    check(old == probe(xml[rows[6][stage]['before']['name']]))
    check(old == probe(xml[rows[7][stage]['before']['name']], token, 'SAVED', token))
    check(new == probe(xml[rows[10][stage]['before']['name']], token))

    OUT['gate'] = stage + '_selection'
    before, after, reopened = read(folder/'picker.json')
    scan = [number(p) for group in (before, after, reopened) for p in group]
    check(scan == sorted(set(scan)) and reopened[-1] == points['preselect'])
    check(number(before[-1]) < number(points['original']) < number(after[0]))
    page = samples['preselect']
    history = {n for group in page if group.get('resource-id') == H+'ll_his_list' for n in group.iter()}
    choice, = (n for n in page if n not in history and n.get('resource-id') == H+'tv_name'
               and n.get('text') == 'ATW Probe')
    line, = (row for box in page if box.get('class', '').endswith('RecyclerView')
             for row in box if choice in row.iter())
    button = element(line.iter(), H+'iv_btn')
    check(button in page and button not in history and button.get('content-desc') == '选择')
    check(button.get('clickable') == button.get('enabled') == 'true')

    OUT['gate'] = stage + '_inventory'
    label = session['clone_name']
    check(label in ('ATW Probe', 'ATW Probe(1)'))
    for key in ('selected', 'options'):
        check(element(samples[key], H+'et_name').get('text') == label)
    home, tasks = inventory(samples['baseline']), inventory(samples['initial_tasks'])
    check(set(tasks) <= set(home) and all(not s.casefold().startswith('atw probe') for s in home))
    for key in ('initial_tasks', 'running', 'stopped', 'final_tasks'):
        check(any('任务管理' in (n.get('text'), n.get('content-desc')) for n in samples[key]))
    for key in ('baseline', 'removed', 'final_home'):
        check(inventory(samples[key]) == home)
        element(samples[key], H+'iv_btn_create')
    for nodes in (samples['created'], xml[rows[4][stage]['after']['name']],
                  xml[rows[7][stage]['after']['name']], samples['delete_row']):
        check(inventory(nodes) == sorted(home + [label]))
        check(card(nodes, label, 'iv_logo').get('long-clickable') == 'true')
    check(inventory(samples['running']) == sorted(tasks + [label]))
    check(card(samples['running'], label, 'tv_btn').get('text') == '停止')
    check(inventory(samples['stopped']) == inventory(samples['final_tasks']) == tasks)

    OUT['gate'] = stage + '_removal'
    four = [number(points[k]) for k in ('delete_row', 'delete_menu', 'delete_dialog', 'removed')]
    check(four == list(range(four[0], four[0]+4)))
    menu, dialog = samples['delete_menu'], samples['delete_dialog']
    item = element(menu, H+'ll_btn_delete')
    check(item in list(element(menu, H+'ll_menu')) and item.get('clickable') == 'true')
    check([n.get('text') for n in item.iter() if n.get('text')] == ['删除'])
    check(not any(re.search('全部|批量|所有|全局', n.get('text', '')) for n in menu))
    check([n.get('text') for n in dialog if n.get('text')] ==
          ['警告', '这将删除CloneApp中应用的所有数据,并且无法恢复。', '取消', '删除'])
    check([n for n in dialog if n.get('clickable') == 'true'] ==
          [element(dialog, H+'tv_btn_cancel'), element(dialog, H+'tv_btn_del')])

    OUT['gate'] = stage + '_actions'
    events = read(folder/'actions.json')
    actions(events, {k: time(sequence[n]['at']) for k, n in names.items()}, start, closed)
    OUT[stage] = dict(steps=ranges, passed=len(ranges), pairs=len(records), actions=len(events),
                      changed_process=True, isolated=True, restored=True, removed=True, closed=True)
    images = {sequence[names[k]]['_image'] for k in ('opened', 'saved', 'reopened')}
    return (home, tasks), original | {old, new}, images


def business(root, task):
    OUT['gate'] = 'submission'
    check(task['key'] == root.name and re.fullmatch('ui-[a-f0-9]{16}', root.name))
    check(task['revision'] == REV and task['version'] == VERSION and task['operator_sha256'] == CONSOLE)
    check(task['status'] == 'verified' and task['exit_code'] == 0 and task['phase'] == 'replay')
    check(task['cleanup'] == 'confirmed' and task['restored'] is True)
    check(task['origin'] == 'console' and task['profile'] == 'paired')
    for key in ('device_key', 'apk_sha256', 'build'):
        check(re.fullmatch('[a-f0-9]{64}', task[key]))
    submission = read(root/'submission.json')
    check(submission['status'] == 'queued' and submission['exit_code'] == 2)
    same(submission, task, 'key queued version revision profile origin operator_sha256 build apk_sha256')
    check(task['submission_sha256'] == digest(raw(root/'submission.json')))
    check(task['plan_sha256'] == PLAN == digest(raw(root/'frozen.json')))

    OUT['gate'] = 'artifacts'
    artifacts = 'cases.json report.html features.xlsx frames.json sessions.json evidence.json'.split()
    check(task['artifacts'] == {k: digest(raw(root/k)) for k in artifacts})
    index = read(root/'evidence.json')
    same(index, task, 'profile origin key build plan_sha256 submission_sha256 apk_sha256')
    check(index['files'] == {f'{s}/{p.name}': digest(raw(p)) for s in STAGES
                             for p in (root/s).glob('*.json')})
    for k in ('frames', 'sessions'):
        check(index[k] == task['artifacts'][k+'.json'])
    report = read(root/'cases.json')
    rows = report['cases']
    check(report['target'] == HOST and [r['id'] for r in rows] == IDS)
    check(all(r['status'] == 'verified' for r in rows))
    check(read(root/'frozen.json') == [{k: r[k] for k in ('id', 'steps', 'expected')} for r in rows])
    sessions = read(root/'sessions.json')
    check([s['stage'] for s in sessions] == list(STAGES))
    check(all(sessions[0][k] != sessions[1][k] for k in ('token', 'alias')))

    OUT['gate'] = 'frames'
    records = read(root/'frames.json')
    xml = frames(root, records)
    OUT.update(png=len(records), xml=len(xml))
    progress = read(root/'progress.json')
    check(progress['stage'] == 'replay' and progress['step'] == 'L11' and progress['state'] == 'passed')
    check(progress['frames'] == len(records))
    start, end = time(task['started']), time(task['ended'])
    results, bindings, offset = [], [], 0
    for stage, s in zip(STAGES, sessions):
        OUT['gate'] = stage + '_session'
        check(progress['steps'][stage] == dict.fromkeys(IDS, 'passed') and progress['counts'][stage] == 11)
        folder = root/stage
        same(task, s, 'key build device_key plan_sha256')
        check(s['cleanup'] == 'confirmed' and s['restored'] is True)
        release = read(folder/'session.private.json')
        closed = time(release['at'])
        check(release['closed'] is True and start <= closed <= end)
        rec = read(folder/'fixture.json')
        check(rec == s['fixture'] and rec['sha256'] == task['apk_sha256'])
        check(all(rec[k] is True for k in ('absent_before', 'installed', 'uid_verified', 'removed', 'absent_after')))
        host, uid = rec['host_uid'], rec['uid']
        check(type(host) is int and type(uid) is int and host > 0 and uid > 0 and uid != host)
        check(host == sessions[0]['fixture']['host_uid'] and host//100000 == uid//100000)
        stop = offset + sum(r['session'] == s['alias'] for r in records)
        results.append(round_check(folder, s, rows, records[offset:stop], xml, bindings, start, closed))
        start, offset = closed, stop
    OUT['gate'] = 'independence'
    a, b = results
    check(offset == len(records) and bindings == index['bindings'])
    check(a[0] == b[0] and a[1].isdisjoint(b[1]) and len(a[2] | b[2]) == 6)
    OUT.update(business=True, independent=True)


def deputy(root, task, task_hash):
    OUT['gate'] = 'consent'
    schema = 'codex-deputy-v1'
    check(read(root/'deputy-consent.json') == dict(key=task['key'], review=schema, explicit=True,
                                                  submission_sha256=task['submission_sha256']))
    folder = root/'deputy'
    check(not folder.is_symlink() and folder.is_dir())
    OUT['gate'] = 'request'
    request = raw(folder/'request.txt')
    check(digest(request) == PROMPT and len(request) == 1814)
    OUT.update(input_bytes=len(request), input_sha256=digest(request))
    receipt = read(root/'deputy.json')
    check(receipt == read(folder/'receipt.json') and receipt['schema'] == schema)
    same(receipt, task, 'revision version')
    check(receipt['input_sha256'] == PROMPT and receipt['input_bytes'] == len(request))
    check(receipt['task_sha256'] == task_hash and receipt['facts_sha256'] == FACTS)
    check(time(task['ended']) <= time(receipt['started']) <= time(receipt['ended']))
    check(receipt['assignment'] == '双轮反例复核' and receipt['elapsed_ms'] >= 0)
    OUT['gate'] = 'client'
    meta = read(folder/'response.json')
    same(meta, receipt, 'model route model_source client_exit http_status tool_calls usage usage_check response_sha256')
    check(meta['route'] == 'deepseek-official/deepseek-flash' and meta['model'] == 'deepseek-flash')
    check(meta['model_source'] == 'client_config' and meta['http_status'] is None)
    check(all(type(meta[k]) is int and meta[k] == 0 for k in ('client_exit', 'tool_calls')))
    check(re.fullmatch('[a-f0-9]{64}', meta['response_sha256']))
    usage = meta['usage']
    check(usage.keys() <= {'prompt_tokens', 'completion_tokens', 'total_tokens'})
    check(all(type(n) is int and 0 <= n <= 10**8 for n in usage.values()))
    state = 'unknown'
    if len(usage) == 3:
        summed = usage['prompt_tokens'] + usage['completion_tokens']
        state = 'consistent' if summed == usage['total_tokens'] else 'unreconciled'
    check(state == meta['usage_check'])
    OUT.update(usage_check=state, client_exit=0, reported_tool_events=0)

    OUT['gate'] = 'answer'
    data = raw(folder/'result.txt')
    check(0 < len(data) <= 12000 and len(data) == receipt['output_bytes'])
    check(digest(data) == receipt['output_sha256'])
    OUT.update(output_bytes=len(data), output_sha256=digest(data))
    answer = data.decode('utf-8').strip()
    fence = chr(96)*3
    if answer.startswith(fence):
        lines = answer.splitlines()
        check(lines[0] in (fence, fence+'json') and lines[-1] == fence)
        answer = '\n'.join(lines[1:-1])
    parsed = json.loads(answer, object_pairs_hook=unique)
    check(set(parsed) == {'focus', 'diagnosis', 'counterexample', 'check'} and parsed['focus'] == 'L10')
    texts = [parsed[k] for k in ('diagnosis', 'counterexample', 'check')]
    check(len(set(texts)) == 3 and all(re.fullmatch('[一-鿿，、。]{6,100}', v) for v in texts))
    check(re.search('若|假如|如果|可能|即使|假设|即便|倘若', texts[1]))
    check(re.match('核对|核查|核实|复核|对照|比对|比较|查看|检查|审阅|对比|查阅', texts[2]))
    check(receipt['status'] == 'completed' and receipt['exit_code'] == 0 and parsed == receipt['result'])
    OUT['deputy'] = True


def main():
    try:
        directory, = sys.argv[1:]
        root = Path(directory)
        for path in (root, root/'first', root/'replay'):
            check(not path.is_symlink() and path.is_dir())
        task_hash = digest(raw(root/'task.json'))
        task = read(root/'task.json')
        business(root, task)
        deputy(root, task, task_hash)
        OUT['gate'] = 'stability'
        check(digest(raw(root/'task.json')) == task_hash)
        OUT['gate'] = 'ok'
    except Exception:
        pass  # Never print source paths, diagnostics or record contents.
    print(json.dumps(OUT, sort_keys=True))
    return 0 if OUT['gate'] == 'ok' else 2


if __name__ == '__main__':
    sys.exit(main())
