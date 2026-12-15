"""Task storage, runtime provenance and shared fail-closed checks."""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
POLICY = json.loads((HERE / 'policy.json').read_text(encoding='utf8'))


def require(condition, error):
    if not condition:
        raise RuntimeError(error)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()


def read(p):
    return p.read_bytes() if p.suffix != '.json' else json.loads(p.read_bytes())


def put(p, data):
    temp = p.with_name(f'.{p.name}.{os.getpid()}.tmp')
    with temp.open('wb') as f:
        f.write(data if isinstance(data, bytes) else canonical(data))
        f.flush()
        os.fsync(f.fileno())
    temp.replace(p)


def manifest():
    files = sorted([*HERE.glob('*.py'), HERE / 'index.html', HERE / 'policy.json',
                    HERE.parent / '__init__.py', HERE.parent / 'explore.py'])
    named = {str(p.relative_to(HERE.parents[1])): sha(p.read_bytes()) for p in files}
    return {'runtime': named, 'build': sha(canonical(named)), 'config': POLICY,
            'policy_sha256': named['workbench/blind/policy.json'],
            'safety_sha256': named['workbench/blind/screen.py'],
            'strategy_sha256': named['workbench/blind/engine.py']}


def audit(folder):
    """Install before loading target information. Audit rejected inputs as well."""
    log = folder / 'inputs.json'
    ledger = dict(flow_files=[], target_rules=[], denied=[], modules=[], opened=[])
    put(log, ledger)

    def observe(event, args):
        if event != 'open' or not isinstance(args[0], (str, bytes)):
            return
        path = Path(os.fsdecode(args[0]))
        if 'at01' in path.parts or path.name.lower().startswith('flow'):
            ledger['denied'].append(path.name)
            raise PermissionError('禁止载入预写流程')
        if path.suffix in {'.py', '.pyc', '.json'} and path.name not in ledger['opened']:
            ledger['opened'].append(path.name)
    sys.addaudithook(observe)

    def persist():
        ledger['modules'] = sorted(k for k in sys.modules if k.startswith('workbench'))
        ledger['sample_ns'] = time.time_ns()
        put(log, ledger)
        require(not ledger['denied'] and not any('at01' in m for m in ledger['modules']),
                '预写流程隔离检查失败')
    return persist
