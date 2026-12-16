"""One dispatch via the official Mac client or the explicitly configured HTTPS API."""
from hashlib import sha256
from http.client import HTTPSConnection, HTTPException
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROUTE = 'https://api.deepseek.com/chat/completions'
MODEL = 'deepseek-flash'
HARNESS = '/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh'
CLIENT = 'deepseek-official/' + MODEL
PATCH = """- id: credentials
  disabled: false
- id: authorization
  disabled: false
- id: deepseek-account
  disabled: false
- id: agent-default-model
  config:
    provider: deepseek-official
    model: deepseek-flash
"""



class CallError(Exception):
    """Do not propagate provider bodies, credential errors or transport diagnostics."""
    def __init__(self, status, reason, http_status=None):
        super().__init__(reason)
        self.status, self.reason, self.http_status = status, reason, http_status


def _configured():
    # The HTTP transport is for an explicit API environment outside the Mac client.
    value = os.environ.get('DEEPSEEK_API_KEY', '')
    if not re.fullmatch(r'[A-Za-z0-9._-]{16,256}', value):
        raise CallError('blocked', '本机未能使用既有模型配置，未发送请求')
    return value


def is_flash(model):
    return type(model) is str and bool(
        re.fullmatch('deepseek-(?:v[0-9.]+-)?flash(?:-[A-Za-z0-9.-]+)?', model))


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError('客户端事件字段重复')
    return fields


def _client_answer(raw):
    finals, steps = [], []
    for line in raw.splitlines():
        if not line.strip():
            continue
        event = json.loads(line, object_pairs_hook=_unique_fields)
        kind = event.get('type', event.get('event'))
        names = [event[k] for k in ('type', 'event', 'phase') if k in event]
        if (not isinstance(kind, str) or event.get('event', kind) != kind or
                any(not isinstance(k, str) or 'tool' in k.lower() or 'error' in k.lower()
                    or k.lower() in ('failed','failure','cancelled') for k in names)
                or event.get('tool_calls') or event.get('toolCalls') or event.get('error')):
            raise ValueError
        if kind == 'final':
            finals.append(event)
        if kind == 'status' and event.get('phase') == 'step_end':
            steps.append(event.get('usage') or {})
    final, = finals
    if final['reason']['kind'] != 'completed' or not isinstance(final['text'], str):
        raise ValueError
    if len(steps) > 1 or not 0 < len(final['text'].encode()) <= 12000:
        raise ValueError
    usage = steps[0] if steps else {}
    keys = {'inputTokens':'prompt_tokens', 'outputTokens':'completion_tokens',
            'cacheReadTokens':'cache_read_tokens', 'cacheWriteTokens':'cache_write_tokens',
            'totalTokens':'total_tokens'}
    # The route is a local choice. dsh does not attest a server-side model name or HTTP status.
    return dict(model=MODEL, model_source='client_config', route=CLIENT, http_status=None,
                client_exit=0, tool_calls=0, content=final['text'],
                usage={v:usage[k] for k,v in keys.items() if k in usage},
                response_sha256=sha256(raw).hexdigest())


def _mac(prompt):
    # A new empty working directory per request. The account remains entirely in dsh.
    env = {k:os.environ[k] for k in ('HOME','LANG','TMPDIR','USER','LOGNAME') if k in os.environ}
    env['PATH'] = '/usr/bin:/bin:/usr/sbin:/sbin'
    try:
        with TemporaryDirectory(prefix='atw-review-') as tmp:
            patch = Path(tmp)/'route.yml'
            patch.write_text(PATCH, encoding='utf-8')
            job = Path(tmp)/'empty'
            job.mkdir(mode=0o700)
            result = subprocess.run(
                [HARNESS, '--profile','headless','--patch', str(patch),
                 '--permission-mode','read-only','--approval-policy','never','--json','-'],
                input=prompt.encode('utf-8'), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=150, cwd=job, env=env, check=False)
    except (FileNotFoundError, PermissionError):
        raise CallError('blocked', '未能启动本机官方客户端，未切换其他通道') from None
    except (OSError, subprocess.SubprocessError):
        raise CallError('unknown', '客户端请求结果未知，未重发') from None
    if result.returncode:
        raise CallError('unknown', '官方客户端未正常结束，未重发')
    try:
        return _client_answer(result.stdout)
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        raise CallError('invalid', '客户端终态、工具或用量记录不符合要求') from None


def call(prompt):
    if os.environ.get('ATW_DEEPSEEK_OFFLINE') == '1':
        raise CallError('blocked', '离线自检，未读取模型配置或发送请求')
    if type(prompt) is not str or not 0 < len(prompt.encode()) <= 12000:
        raise CallError('blocked', '请求超出允许范围')
    if sys.platform == 'darwin':
        return _mac(prompt)
    body = json.dumps(dict(model=MODEL, messages=[dict(role='user', content=prompt)],
                           max_tokens=1000, stream=False, thinking=dict(type='disabled'),
                           response_format=dict(type='json_object')),
                      ensure_ascii=False, separators=(',', ':')).encode()
    # No redirect, retry, proxy, user-selected endpoint, file upload or tool schema.
    headers = {'Content-Type':'application/json', 'Authorization':'Bearer ' + _configured()}
    conn = HTTPSConnection('api.deepseek.com', timeout=60)
    try:
        conn.request('POST', '/chat/completions', body, headers)
        reply = conn.getresponse()
        if reply.status in (408, 504) or reply.status >= 500:
            raise CallError('unknown', '服务端未确认模型结果，可能已计费，未重发', reply.status)
        if reply.status != 200:
            raise CallError('blocked', '模型服务未接受请求，未重发', reply.status)
        raw = reply.read(65537)
    except (HTTPException, OSError):
        raise CallError('unknown', '模型请求结果未知，未重发') from None
    finally:
        conn.close()
    try:
        if len(raw) > 65536:
            raise ValueError
        data = json.loads(raw)
        item, = data['choices']
        message = item['message']
        if (item.get('finish_reason') != 'stop' or message.get('role') != 'assistant'
                or message.get('tool_calls') or type(message['content']) is not str
                or not message['content'].strip() or not isinstance(data.get('usage', {}), dict)
                or not is_flash(data['model'])):
            raise ValueError
        return dict(model=data['model'], route=ROUTE, http_status=200, content=message['content'],
                    response_sha256=sha256(raw).hexdigest(), usage=data.get('usage', {}))
    except (KeyError, TypeError, ValueError, RecursionError):
        raise CallError('invalid', '服务已响应，但缺少完整的目标模型结果', 200) from None
