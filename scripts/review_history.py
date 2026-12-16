"""Compare completed, serial preview.3 Mac pairs in one quiescent local queue.

Usage: python3 -I -B -S scripts/review_history.py [--html] EARLIER LATER [LATER...]
Exit 0 means independent local records. Exit 2 means inconsistent or insufficient
evidence. No device, network, client invocation, file writes or runtime imports.
This cannot establish provider-side request count or authenticate rewritten files.
"""
from datetime import datetime, timedelta, timezone
from html import escape
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import sys
from types import SimpleNamespace
import xml.etree.ElementTree as ET
import zlib

READER_SHA256 = 'dd787a83d013219f2d069c0e867c7991418df26ab3c8779f5308c707ab4d2747'
SCHEMA = 'console-history-v1'
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def require(condition, gate):
    if not condition:
        raise Conflict(gate)


class Conflict(Exception):
    """Only constant names of failed checks may leave the machine."""


def reader():
    # Pin the independent reader, not a similarly named package in the environment.
    path = Path(__file__).resolve().with_name('review_pair.py')
    require(not path.is_symlink() and sha256(path.read_bytes()).hexdigest() == READER_SHA256,
            'reader')
    return SimpleNamespace(**runpy.run_path(str(path)))


def milliseconds(value):
    # The queue uses integer epoch nanoseconds. Workbench timestamps truncate to ms.
    delta = value - EPOCH
    return delta // timedelta(milliseconds=1)


def distinct(seen, category, value):
    bucket = seen.setdefault(category, set())
    require(value not in bucket, category)
    bucket.add(value)


def scanlines(audit, image):
    """Hash the filtered PNG scanlines, independent of chunking and zlib level."""
    audit.png(image)  # Validate dimensions, chunk bounds and CRCs first.
    pos, stream, digest = 8, zlib.decompressobj(), sha256()
    remaining = 128 << 20
    while pos < len(image):
        end = pos + 8 + int.from_bytes(image[pos:pos+4], 'big')
        if image[pos+4:pos+8] == b'IDAT':
            data = image[pos+8:end]
            while data:
                block = stream.decompress(data, min(remaining+1, 1 << 20))
                remaining -= len(block)
                require(remaining >= 0 and not stream.unused_data, 'png')
                digest.update(block)
                data = stream.unconsumed_tail
        pos = end + 4
    require(stream.eof and remaining < 128 << 20, 'png')
    return digest.digest()


def observe_session(audit, root, session, seen):
    distinct(seen, 'session', session['alias'])
    distinct(seen, 'marker', session['token'])
    witnesses = audit.read(root/session['stage']/'witnesses.json')
    # Inventory screens can legitimately repeat. The Probe screens show random
    # process IDs. Original-app observations within a session may be identical.
    originals, original_images = set(), set()
    for key in ('original', 'isolated', 'final_original', 'opened', 'saved',
                'reopened', 'clear_input', 'cleared'):
        proof = witnesses[key]
        name = proof['name']
        require(re.fullmatch(r'frame-[0-9]{5}', name), 'frame')
        image = audit.raw(root/(name+'.png'))
        require(audit.digest(image) == proof['png'], 'frame')
        signature = scanlines(audit, image)
        original = key in ('original', 'isolated', 'final_original')
        if original:
            original_images.add(signature)
        else:
            distinct(seen, 'image', signature)
        if not original and key not in ('opened', 'reopened'):
            continue  # The pair reader binds these states to the running process.
        xml = audit.raw(root/(name+'.xml'))
        require(audit.digest(xml) == proof['xml'] and b'<!DOCTYPE' not in xml.upper(), 'frame')
        nodes = list(audit.visible(ET.fromstring(xml.decode('utf-8'))))
        pid = audit.probe(nodes, session['token'] if key == 'reopened' else 'EMPTY')
        if original:
            originals.add(pid)
        else:
            require(pid not in seen.get('original_process', ()), 'clone_process')
            distinct(seen, 'clone_process', pid)
    for pid in originals:
        require(pid not in seen['clone_process'], 'original_process')
        distinct(seen, 'original_process', pid)
    for signature in original_images:
        distinct(seen, 'image', signature)


def inspect(root, seen):
    audit = reader()  # Fresh per-task audit state.
    for path in (root, root/'first', root/'replay', root/'deputy'):
        require(not path.is_symlink() and path.is_dir(), 'directory')
    task_hash = audit.digest(audit.raw(root/'task.json'))
    receipt_hash = audit.digest(audit.raw(root/'deputy.json'))
    task = audit.read(root/'task.json')
    distinct(seen, 'task', task_hash)
    distinct(seen, 'task_key', task['key'])
    distinct(seen, 'submission', task['submission_sha256'])
    try:
        audit.business(root, task)
        audit.deputy(root, task, task_hash)
    except Exception:
        raise Conflict('pair_'+audit.OUT['gate']) from None
    require(audit.read(root/'deputy-consent.json')['explicit'] is True, 'consent')
    receipt = audit.read(root/'deputy.json')
    sessions = audit.read(root/'sessions.json')
    distinct(seen, 'receipt', receipt_hash)
    distinct(seen, 'evidence', task['artifacts']['evidence.json'])
    # Identical anonymized prompts and even identical prose are valid. The raw
    # client event envelope should provide independent evidence for each call.
    distinct(seen, 'client_response', receipt['response_sha256'])
    for session in sessions:
        observe_session(audit, root, session, seen)
    queued = task['queued']
    require(type(queued) is int and queued > 0, 'clock')
    queued_ms = queued // 1_000_000
    started = audit.time(task['started'])
    finished = audit.time(task['ended'])
    assigned = audit.time(receipt['started'])
    returned = audit.time(receipt['ended'])
    require(queued_ms <= milliseconds(started) and started <= finished <= assigned <= returned,
            'clock')
    require(type(receipt['elapsed_ms']) is int and receipt['elapsed_ms'] >= 0, 'duration')
    identity = (task['device_key'], task['build'], task['apk_sha256'], task['plan_sha256'],
                task['operator_sha256'], sessions[0]['fixture']['host_uid'])
    for field in ('exit_code', 'client_exit', 'tool_calls'):
        require(type(receipt[field]) is int and receipt[field] == 0, 'client')
    require(type(task['exit_code']) is int and task['exit_code'] == 0, 'business')
    row = dict(task_sha256=task_hash, receipt_sha256=receipt_hash,
               evidence_sha256=task['artifacts']['evidence.json'],
               response_sha256=receipt['response_sha256'],
               input_sha256=audit.OUT['input_sha256'], output_sha256=audit.OUT['output_sha256'],
               usage_check=audit.OUT['usage_check'], frames=audit.OUT['png'],
               elapsed_ms=receipt['elapsed_ms'], usage=receipt['usage'],
               first=audit.OUT['first']['pairs'], replay=audit.OUT['replay']['pairs'],
               input_bytes=audit.OUT['input_bytes'], output_bytes=audit.OUT['output_bytes'],
               assigned=assigned.astimezone(timezone.utc).isoformat(timespec='milliseconds'),
               returned=returned.astimezone(timezone.utc).isoformat(timespec='milliseconds'))
    return identity, queued_ms, milliseconds(returned), row


def review(roots):
    require(len(roots) >= 2, 'arguments')
    queue = roots[0].parent
    require(queue.name == 'clone-v1' and not queue.is_symlink(), 'queue')
    seen, rows = {}, []
    baseline = previous = None
    for root in roots:
        require(root.parent == queue, 'queue')
        identity, queued, ended, row = inspect(root, seen)
        require(baseline is None or baseline == identity, 'environment')
        require(previous is None or previous < queued, 'order')
        baseline, previous = identity, ended
        rows.append(row)
    audit = reader()
    for root, row in zip(roots, rows):
        for file, field in (('task.json', 'task_sha256'), ('deputy.json', 'receipt_sha256'),
                            ('evidence.json', 'evidence_sha256'), ('deputy/receipt.json', 'receipt_sha256')):
            require(audit.digest(audit.raw(root/file)) == row[field], 'stability')
    return dict(schema=SCHEMA, gate='ok', revision=audit.REV, tasks=len(rows),
                sessions=len(seen['session']), markers=len(seen['marker']),
                original_processes=len(seen['original_process']), clone_processes=len(seen['clone_process']),
                key_images=len(seen['image']),
                client_responses=len(seen['client_response']), frames=sum(r['frames'] for r in rows),
                records=rows)


def render(history, receipts):
    """Render only the verified fields. No active content, private paths or UI data."""
    require(history['gate'] == 'ok', 'render')
    cards = []
    local = timezone(timedelta(hours=8))
    for i, (record, receipt) in enumerate(zip(history['records'], receipts, strict=True), 1):
        started = datetime.fromisoformat(record['assigned']).astimezone(local)
        opinion = receipt['result']
        usage = record['usage']
        counts = '　'.join(f'{label} {usage.get(key, "未提供")}' for key, label in
                          [('prompt_tokens', '输入'), ('completion_tokens', '输出'), ('total_tokens', '总计')])
        usage_note = {'unreconciled': '分项之和与总计不符，请以服务商账单为准。',
                      'consistent': '分项之和与总计相符。', 'unknown': '客户端用量不完整。'}[record['usage_check']]
        hashes = ''.join(f'<dt>{label}</dt><dd>{escape(record[key+"_sha256"])}</dd>'
                         for key, label in [('task', '工作台任务'), ('evidence', '证据索引'),
                                             ('input', '匿名请求'), ('output', '模型原答'),
                                             ('response', '客户端事件流'), ('receipt', '回执')])
        cards.append(f"""<article>
<div class="minor">任务 {i}　·　{started:%Y-%m-%d %H:%M:%S} 北京时间</div>
<h2>首轮 11/11　复测 11/11</h2>
<p>首轮 {record['first']} 对、复测 {record['replay']} 对截图与 XML。两轮均已还原并关闭会话。</p>
<h3>DeepSeek 对 L10 持久化的反例分析</h3>
<p>耗时 {record['elapsed_ms']/1000:.3f} 秒　·　请求 {record['input_bytes']} 字节　·　原答 {record['output_bytes']} 字节</p>
<dl><dt>待核风险</dt><dd>{escape(opinion['diagnosis'])}</dd>
<dt>假设反例</dt><dd>{escape(opinion['counterexample'])}</dd>
<dt>核查建议</dt><dd>{escape(opinion['check'])}</dd></dl>
<p class="note">模型只收到匿名步骤摘要。原机 XML 显示，停止前后分身进程标识不同，重开后读到本轮值，原应用不含本轮标记。</p>
<p>{counts}<br><small>{usage_note}</small></p>
<details><summary>查看本次 SHA-256</summary><dl class="hash">{hashes}</dl></details></article>""")
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Clone App · 连续委派复核</title>
<style>
*{{box-sizing:border-box}}body{{margin:auto;max-width:1020px;padding:24px 4% 60px;background:#f3f6f8;color:#173143;font:16px/1.65 system-ui,sans-serif}}
header,article{{padding:22px 28px;border-radius:17px;margin:16px 0;overflow-wrap:anywhere}}
header{{background:#122f40;color:white}}header p{{color:#c6edea}}article{{background:white;border:1px solid #dce5e9}}
h1,h2,h3,p{{margin:10px 0}}h1{{font-size:clamp(21px,4vw,32px)}}h2{{font-size:22px}}h3{{font-size:18px;margin-top:18px}}
dl{{display:grid;grid-template-columns:110px 1fr;gap:10px}}dd{{margin:0;min-width:0}}dt,summary{{font-weight:600;color:#11665e}}
.minor,small,footer{{font-size:14px;color:#496174}}.note{{background:#ecf7f4;border-left:3px solid #207466;padding:10px 14px}}
summary{{cursor:pointer}}.hash dd{{font:14px/1.6 monospace}}@media(max-width:600px){{dl{{display:block}}dt{{margin-top:8px}}header,article{{padding:16px}}}}
</style></head><body><header>Android Test Workbench　·　0.2.0-preview.3
<h1>Clone App 连续委派复核</h1>
<p>{history['tasks']} 次工作台任务　·　{history['sessions']} 个独立会话　·　{history['frames']} 对原件　·　{history['client_responses']} 份独立客户端回执</p>
同一设备、业务版本、计划和测试包。每个所选任务都在设备测试结束后自动委派，任务与回执分别核对。</header>
<main>{''.join(cards)}</main><footer>
本地记录核验通过。配置路由为 deepseek-official/deepseek-flash。每次客户端退出码为 0，所报工具事件为 0。
相同匿名输入或回答可以重复。核验会检查不同的任务、提交、会话、标记、原应用与分身进程、关键图片和客户端事件流摘要。
共核对 {history["original_processes"]} 个原应用进程、{history["clone_processes"]} 个分身进程和 {history["key_images"]} 份不同的关键图片数据。
本地仅保存事件流摘要，无法复算完整事件流，无法证明服务端调用次数、实际模型或费用。只涵盖选定的成功任务及 11 步业务链。</footer></body></html>"""


def main(args):
    try:
        html = args[:1] == ['--html']
        roots = [Path(name) for name in args[int(html):]]
        output = review(roots)
        if html:
            audit = reader()
            receipts = []
            for root, row in zip(roots, output['records'], strict=True):
                raw = audit.raw(root/'deputy.json')
                require(audit.digest(raw) == row['receipt_sha256'], 'stability')
                receipts.append(json.loads(raw, object_pairs_hook=audit.unique))
            sys.stdout.buffer.write(render(output, receipts).encode('utf-8'))
            return 0
    except Conflict as exc:
        output = dict(schema=SCHEMA, gate=str(exc))
    except Exception:
        output = dict(schema=SCHEMA, gate='unreadable')
    print(json.dumps(output, sort_keys=True, separators=(',', ':')))
    return 0 if output['gate'] == 'ok' else 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
