"""Package one existing first-observation report; never run or approve a device."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 4 * 1024 * 1024
FILES = ('report.json', 'report.html', 'manifest.json', 'README.md')
SCHEMA = 'workbench.stage-report/1'
SCOPE = 'first-package-observation/1'

README = """# 首次观察报告包

完整解压后打开 [report.html](report.html)。原始结构化记录在
[report.json](report.json)，文件校验值在 [manifest.json](manifest.json)。

本包记录目标包可见控件的首次投影，以及报告记载的同会话清退结果。
它未判定首页，未执行导航或返回，不包含完整页面层级、截图或业务测试。

打包工具复用了 Workbench 的结果分类器，并从同一 JSON 重算 HTML。
这些检查证明文件一致性；不独立证明输入来自实际手机。合成测试数据
也可能通过文件检查。清单中的源码提交由操作者提供，未经本工具核实。
真实设备来源、准确构建、独立审查和发布结论仍以对应执行记录为准。

此包仅供本地核收，不会自动上传。打包成功不代表设备验收或发布批准。
"""


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _read(path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f'expected a regular file: {path.name}')
    with path.open('rb') as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError(f'file exceeds report limit: {path.name}')
    return data


def _json(data):
    def invalid(value):
        raise ValueError(f'non-finite JSON value: {value}')
    result = json.loads(data, parse_constant=invalid)
    if not isinstance(result, dict):
        raise ValueError('expected a JSON object')
    return result


def _validate_report(raw, html):
    from workbench.business_html import render
    from workbench.observed_trace import initial_result

    data = _json(raw)
    if data.get('schema') != 1 or initial_result(data) != 'complete':
        raise ValueError('report is not a complete first observation')
    if data.get('page_evidence') or data.get('rule_hashes') or data.get('rule_classifications'):
        raise ValueError('this exporter only supports the first-observation report')
    if html != render(data, run_root=None, rule_definitions=()).encode('utf-8'):
        raise ValueError('report.html does not match this report.json')


def package_report(run_directory, output, *, source_sha):
    """Export consistent bytes. A successful export is not a live-test verdict."""

    if not isinstance(source_sha, str) or not re.fullmatch(r'[0-9a-f]{40}', source_sha):
        raise ValueError('source_sha must be a full lowercase commit reference')
    root, output = Path(run_directory), Path(output)
    if not root.is_dir() or root.is_symlink():
        raise ValueError('expected an existing run directory')
    if os.path.lexists(root / 'report-errors.json'):
        raise ValueError('derived report errors must be resolved before packaging')
    raw = _read(root / 'report.json')
    html = _read(root / 'report.html')
    _validate_report(raw, html)

    payload = {'report.json': raw, 'report.html': html}
    manifest = dict(schema=SCHEMA, scope=SCOPE, reported_result='complete',
                    source_reference=dict(sha=source_sha, verification='operator_supplied'),
                    evidence_origin='not_verified_by_packager', html_matches_report=True,
                    files={name: dict(sha256=_digest(value), size=len(value))
                           for name, value in payload.items()})
    payload['manifest.json'] = (json.dumps(manifest, ensure_ascii=False, indent=2,
                                          sort_keys=True) + '\n').encode('utf-8')
    payload['README.md'] = README.encode('utf-8')
    # Stage in the destination filesystem, then publish without replacing a file.
    with tempfile.TemporaryDirectory(prefix='.stage-report-', dir=output.parent) as temporary:
        staged = Path(temporary) / 'report.zip'
        with staged.open('xb') as stream:
            os.chmod(staged, 0o600)
            with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
                for name in FILES:
                    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.external_attr = (stat.S_IFREG | 0o600) << 16
                    archive.writestr(info, payload[name])
        verify_package(staged)
        os.link(staged, output)
    return manifest


def verify_package(path):
    """Check an archive without extracting files or changing provenance claims."""
    with zipfile.ZipFile(path) as archive:
        members = archive.infolist()
        if len(members) != len(FILES) or {x.filename for x in members} != set(FILES):
            raise ValueError('unexpected or duplicate archive members')
        if any(x.file_size > LIMIT for x in members):
            raise ValueError('archive member exceeds report limit')
        values = {name: archive.read(name) for name in FILES}
    manifest = _json(values['manifest.json'])
    if not (manifest.get('schema') == SCHEMA and manifest.get('scope') == SCOPE
            and manifest.get('reported_result') == 'complete'
            and manifest.get('evidence_origin') == 'not_verified_by_packager'
            and manifest.get('html_matches_report') is True):
        raise ValueError('invalid report manifest')
    reference = manifest.get('source_reference')
    if not (isinstance(reference, dict) and reference.get('verification') == 'operator_supplied'
            and isinstance(reference.get('sha'), str)
            and re.fullmatch(r'[0-9a-f]{40}', reference['sha'])):
        raise ValueError('invalid source reference')
    expected = {name: dict(sha256=_digest(values[name]), size=len(values[name]))
                for name in ('report.json', 'report.html')}
    if manifest.get('files') != expected or values['README.md'] != README.encode('utf-8'):
        raise ValueError('archive content does not match the manifest')
    _validate_report(values['report.json'], values['report.html'])
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    create = sub.add_parser('create', help='package an existing first-observation report')
    create.add_argument('run_directory', type=Path)
    create.add_argument('--source-sha', required=True, help='operator-supplied source reference')
    create.add_argument('--output', required=True, type=Path)
    verify = sub.add_parser('verify', help='verify package bytes without extraction')
    verify.add_argument('archive', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == 'create':
            package_report(args.run_directory, args.output, source_sha=args.source_sha)
        else:
            verify_package(args.archive)
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as error:
        print(f'package_error: {error}', file=sys.stderr)
        return 2
    print('Report package bytes verified. Device execution origin remains independently unverified.')
    return 0


if __name__ == '__main__':
    sys.path.insert(0, str(ROOT))
    raise SystemExit(main())
