"""Single, tool-free request via the operator's existing DeepSeek configuration."""
from hashlib import sha256
from http.client import HTTPSConnection, HTTPException
import json
import os
import re
import subprocess
import sys

ROUTE = 'https://api.deepseek.com/chat/completions'
MODEL = 'deepseek-flash'
SERVICE = 'dev.atw.deepseek.api.v2'


class CallError(Exception):
    """Do not propagate provider bodies, credential errors or transport diagnostics."""
    def __init__(self, status, reason, http_status=None):
        super().__init__(reason)
        self.status, self.reason, self.http_status = status, reason, http_status


def _configured():
    # The operator's own service, never a browser credential, file scan or CLI argument.
    value = os.environ.get('DEEPSEEK_API_KEY', '')
    if not value and sys.platform == 'darwin':
        try:
            key = subprocess.run(['/usr/bin/security', 'find-generic-password', '-s', SERVICE, '-w'],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, timeout=40, check=True)
            value = key.stdout.decode('ascii').strip()
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    if not re.fullmatch(r'[A-Za-z0-9._-]{16,256}', value):
        raise CallError('blocked', '本机未能使用既有模型配置，未发送请求')
    return value


def is_flash(model):
    return type(model) is str and bool(
        re.fullmatch('deepseek-(?:v[0-9.]+-)?flash(?:-[A-Za-z0-9.-]+)?', model))


def call(prompt):
    if os.environ.get('ATW_DEEPSEEK_OFFLINE') == '1':
        raise CallError('blocked', '离线自检，未读取模型配置或发送请求')
    if type(prompt) is not str or not 0 < len(prompt.encode()) <= 12000:
        raise CallError('blocked', '请求超出允许范围')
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
