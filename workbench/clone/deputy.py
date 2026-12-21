"""Codex workbench post-run analysis. No device authority, agent shell or automatic retries."""
from datetime import datetime
import json
from pathlib import Path
import re
import sys
import time

from ..blind.common import canonical, put, read, require, sha
from ..blind.device import now
from . import assessment, deepseek
from .paired import VERSION, submission
from .queue import build, frozen, matches_review

SCHEMA = 'codex-deputy-v1'


def _object(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), '模型结果字段重复')
    return result


def _source(folder):
    task = read(folder/'task.json')
    require(task['key'] == folder.name and task['origin'] == 'console'
            and task['profile'] == 'paired' and task['version'] == VERSION
            and task['build'] == build() and task.get('ended')
            and (task['status'], task['exit_code']) in
                (('blocked', 2), ('failed', 1), ('verified', 0)), '任务状态不允许委派')
    submission(task, folder)
    consent = folder/'deputy-consent.json'
    require(not consent.is_symlink() and consent.is_file() and consent.stat().st_nlink == 1,
            '委派记录异常')
    policy = consent.read_bytes()
    require(matches_review(task, policy), '任务未启用自动委派')
    for name in ('task.json', 'submission.json', 'cases.json', 'progress.json'):
        require(not (folder/name).is_symlink(), '记录类型异常')
    if task['status'] == 'verified':
        require('cases.json' in task['artifacts'], '缺少用例摘要')
    if 'cases.json' in task['artifacts']:
        require(sha((folder/'cases.json').read_bytes()) == task['artifacts']['cases.json'],
                '用例文件不一致')
    facts = assessment.facts(folder)
    data = assessment.prompt(facts).encode('utf-8')
    require(0 < len(data) <= 12000, '输入超过范围')
    assignment = '双轮反例复核' if task['status'] == 'verified' else '未通过步骤归因'
    binding = dict(schema=SCHEMA, assignment=assignment, input_bytes=len(data),
                   input_sha256=sha(data), facts_sha256=sha(canonical(facts)),
                   task_sha256=sha(canonical(task)), version=VERSION, revision=task['revision'])
    binding['review_sha256'] = sha(policy)
    return binding, data, facts


def _usage(counts, *, client):
    # DSH may report cache reads/writes separately. HTTP and historic three-field
    # receipts keep their original semantics. Never infer cache hits from a gap.
    parts = ('prompt_tokens', 'completion_tokens')
    cache = ('cache_read_tokens', 'cache_write_tokens')
    if client and any(name in counts for name in cache):
        parts += cache
    fields = parts + ('total_tokens',)
    usage = {}
    for name in fields:
        if name in counts:
            value = counts[name]
            if type(value) is int and 0 <= value <= 10**8:
                usage[name] = value
            elif name in cache:
                # Retain a missing-value marker so re-reading this receipt
                # cannot mistake bad cache data for a legacy three-field record.
                usage[name] = None
    if any(usage.get(name) is None for name in fields):
        return usage, 'unknown'
    equal = sum(usage[name] for name in parts) == usage['total_tokens']
    return usage, 'consistent' if equal else 'unreconciled'


def _metadata(response):
    model, route = response['model'], response['route']
    require(deepseek.is_flash(model), '模型回执无效')
    if route == deepseek.CLIENT:
        require(response['http_status'] is None and response['client_exit'] == 0
                and response['tool_calls'] == 0 and response['model_source'] == 'client_config'
                and model == deepseek.MODEL, '官方客户端回执无效')
        origin = dict(model_source='client_config', client_exit=0, tool_calls=0)
    else:
        require(response['http_status'] == 200 and route == deepseek.ROUTE, '接口回执无效')
        origin = dict(model_source='provider_response')
    usage, usage_check = _usage(response['usage'], client=route == deepseek.CLIENT)
    return dict(model=model, route=route, usage=usage, usage_check=usage_check,
                http_status=response['http_status'], **origin,
                response_sha256=response['response_sha256'])


def _answer(facts, raw):
    text = raw.decode('utf-8').strip()
    if text.startswith(chr(96)*3):
        lines = text.splitlines()
        require(lines[0] in (chr(96)*3, chr(96)*3+'json') and lines[-1] == chr(96)*3, '回答格式无效')
        text = '\n'.join(lines[1:-1])
    answer = json.loads(text, object_pairs_hook=_object)
    require(type(answer) is dict, '返回结构无效')
    verified = assessment.validate(facts, answer)
    require(verified == answer, '输出内容非原始模型结果')
    return verified


def verify(folder):
    """Verify the local record; this consistency check is not a provider signature."""
    folder = Path(folder)
    try:
        private = folder/'deputy'
        binding, data, facts = _source(folder)
        receipt = read(folder/'deputy.json')
        for path in (private, folder/'deputy.json', private/'request.txt', private/'result.txt',
                     private/'receipt.json', private/'response.json'):
            require(not path.is_symlink(), '不接受链接')
        times = [datetime.fromisoformat(v) for v in
                 (read(folder/'task.json')['ended'], receipt['started'], receipt['ended'])]
        require(receipt == read(private/'receipt.json') and receipt['status'] == 'completed'
                and receipt['exit_code'] == 0 and receipt['elapsed_ms'] >= 0
                and all(t.utcoffset() is not None for t in times) and times == sorted(times)
                and all(receipt[k] == value for k, value in binding.items()), '委派回执不符')
        require((private/'request.txt').read_bytes() == data, '请求内容不符')
        raw = (private/'result.txt').read_bytes()
        meta = read(private/'response.json')
        require(sha(raw) == receipt['output_sha256'] and len(raw) == receipt['output_bytes']
                and _answer(facts, raw) == receipt['result']
                and all(receipt[k] == v for k,v in _metadata(meta).items())
                and re.fullmatch('[a-f0-9]{64}', receipt['response_sha256']), '返回摘要不符')
        return 0
    except Exception:
        return 2


def dispatch(folder):
    """Claim once per task even after interruption. Failure never changes device results."""
    folder = Path(folder)
    private = folder/'deputy'
    public = folder/'deputy.json'
    # No retry, including network ambiguity. Re-opening the page only reads.
    try:
        if folder.is_symlink() or public.exists() or public.is_symlink():
            return verify(folder)
        private.mkdir(mode=0o700)
    except FileExistsError:
        return verify(folder)
    except OSError:
        return 2
    start = time.monotonic()
    record = dict(schema=SCHEMA, status='pending', exit_code=2, started=now(),
                  assignment='核对任务输入', usage={}, http_status=None,
                  route=deepseek.CLIENT if sys.platform == 'darwin' else deepseek.ROUTE)
    put(public, record)
    try:
        binding, data, facts = _source(folder)
        record.update(binding)
        put(private/'request.txt', data)
        record.update(status='running')
        put(public, record)
        response = deepseek.call(data.decode('utf-8'))
        record.update(status='invalid')
        metadata = _metadata(response)
        record.update(metadata)
        frozen(private/'response.json', metadata)
        raw = response['content'].encode('utf-8')
        record.update(output_bytes=len(raw), output_sha256=sha(raw))
        put(private/'result.txt', raw)
        result = _answer(facts, raw)
        require(_source(folder)[0] == binding, '分析期间任务变化')
        record.update(result=result, status='completed', exit_code=0)
    except deepseek.CallError as exc:
        record.update(status=exc.status, http_status=exc.http_status, error=exc.reason)
    except Exception:
        if record['status'] == 'running':
            record.update(status='unknown', error='模型请求结果未知，未重发')
        elif record['status'] == 'invalid':
            record.update(error='模型结果未通过本地核对')
        else:
            record.update(status='blocked', error='任务尚未结束或输入证据不完整')
    record.update(ended=now(), elapsed_ms=max(0, round(1000*(time.monotonic()-start))))
    frozen(private/'receipt.json', record)
    put(public, record)
    return verify(folder)


if __name__ == '__main__':
    # This command is deliberately read-only. Dispatch belongs to console.run_task.
    sys.exit(verify(sys.argv[1]) if len(sys.argv) == 2 else 2)
