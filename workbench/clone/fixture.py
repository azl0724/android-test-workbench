"""One temporary ATW Probe installation under the queue's device lease.

The queue pins the digest of the repository build and calls remove only
after UI restoration. An ambiguous mutation is never retried or adopted.
"""
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess

from .lifecycle import Blocked
from .port import HOST, PROBE, check


class Fixture:
    def __init__(self, phone, apk_path, expected_sha):
        check(isinstance(expected_sha, str) and re.fullmatch('[0-9a-f]{64}', expected_sha),
              '缺少夹具构建摘要')
        self._phone = phone
        self._serial = None
        self._apk = Path(apk_path)
        self._digest = expected_sha
        self._identity = None
        self.owned = self.uncertain = False
        self.receipt = dict(sha256=expected_sha, uid=None, absent_before=False,
                            installed=False, removed=False, absent_after=False)

    def _shell(self, *args, data=None):
        self._phone.guard()
        serial = self._phone.serial
        check(serial and serial == self._serial, '夹具设备不一致')
        try:
            result = subprocess.run(
                [os.environ.get('AT01_ADB', 'adb'), '-s', serial, 'shell', '-T', *args],
                input=data, capture_output=True, timeout=45, check=True)
            output = result.stdout.decode('utf-8').strip()
        except (OSError, ValueError, subprocess.SubprocessError):
            raise Blocked('夹具命令未确认') from None
        check(not result.stderr.strip(), '夹具命令有异常输出')
        return output

    def _primary(self):
        users = self._shell('pm', 'list', 'users')
        check(re.fullmatch(r'Users:\s+UserInfo\{0:[^{}\r\n]*:[0-9a-fA-F]+\} running', users)
              and self._shell('am', 'get-current-user') == '0', '未确认唯一主用户')

    def _absence(self):
        # Include retained records. Require positive controls so that an
        # empty or failed query cannot be mistaken for absence.
        self._primary()
        rows = self._shell('pm', 'list', 'packages', '-u', '--user', '0').splitlines()
        check(all(re.fullmatch(r'package:[^\s]+', row) for row in rows)
              and 'package:android' in rows and 'package:' + HOST in rows,
              '夹具安装清单未确认')
        check('package:' + PROBE not in rows, '夹具已有安装记录，禁止覆盖或移除')

    def absent(self):
        check(not self.uncertain and self._identity is None, '夹具状态不允许安装')
        if self._serial is None:
            self._serial = self._phone.serial
        self._absence()
        self.receipt['absent_before'] = True

    def _installed(self):
        self._primary()
        listing = self._shell('pm', 'list', 'packages', '-U', '--show-versioncode',
                              '--user', '0', PROBE)
        match = re.fullmatch(r'package:' + re.escape(PROBE) + r' versionCode:1 uid:(1[0-9]{4})',
                             listing)
        check(match, '夹具包名、版本或 UID 未确认')
        # Only a single base APK is produced by fixtures/clone_probe.
        location = self._shell('pm', 'path', '--user', '0', PROBE)
        check(location.startswith('package:'), '夹具位置回执无效')
        path = location[len('package:'):]
        check(re.fullmatch(r'/data/app/(?:~~[A-Za-z0-9_=-]+/)?' + re.escape(PROBE)
                           + r'-[A-Za-z0-9_=-]+/base\.apk', path), '夹具安装位置未确认')
        check(self._shell('sha256sum', path) == self._digest + '  ' + path,
              '已安装夹具与构建摘要不符')
        return int(match[1]), path

    def install(self):
        try:
            apk = self._apk.read_bytes()
        except OSError:
            raise Blocked('无法读取夹具') from None
        check(apk and sha256(apk).hexdigest() == self._digest, '夹具摘要不符')
        self.absent()  # Repeat after the pre-install picker scan.
        self.uncertain = True
        # -R disables implicit replacement. Stream the exact hashed bytes
        # without staging a file or reopening a potentially changed path.
        check(self._shell('pm', 'install', '-R', '--user', '0', '-S', str(len(apk)),
                          data=apk) == 'Success', '夹具安装未确认')
        self._identity = self._installed()
        self.receipt.update(uid=self._identity[0], installed=True)
        self.owned = True
        self.uncertain = False

    def check(self):
        check(self.owned and not self.uncertain, '未确认本轮夹具归属')
        self.uncertain = True
        check(self._installed() == self._identity, '本轮夹具身份已变化')
        self.uncertain = False

    def remove(self):
        self.check()
        self.uncertain = True
        check(self._shell('pm', 'uninstall', '--user', '0', '--versionCode', '1',
                          PROBE) == 'Success', '夹具卸载未确认')
        self._absence()
        self.receipt.update(removed=True, absent_after=True)
        self.owned = self.uncertain = False
