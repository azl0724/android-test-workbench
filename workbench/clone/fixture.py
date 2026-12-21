"""One temporary ATW Probe installation under the queue's device lease.

The queue pins the digest of the repository build and calls remove only
after UI restoration. An ambiguous mutation is never retried or adopted.
"""
from datetime import datetime
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess

from ..blind.common import canonical
from .lifecycle import Blocked
from .port import HOST, PROBE, check, one


_NUMBER = r'(?:0|[1-9][0-9]*)'
_BASE_APK = (r'/data/app/(?:~~[A-Za-z0-9_=-]+/)?' + re.escape(PROBE)
             + r'-[A-Za-z0-9_=-]+/base\.apk')


def _timestamp(raw):
    try:
        check(re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}', raw),
              '安装时间格式不符')
        return datetime.strptime(raw, '%Y-%m-%d %H:%M:%S')
    except ValueError:
        raise Blocked('安装时间无效') from None


def package_identity(package, current, listing, dump):
    """Cross-check one exact PM result against one active PackageSetting."""
    check(package in (HOST, PROBE) and re.fullmatch(_NUMBER, current), '目标或用户不明确')
    match = re.fullmatch(r'(?:PackageName|package):' + re.escape(package)
                         + r' uid:([1-9][0-9]*)', listing)
    check(match, '缺少唯一包 UID')
    lines = dump.splitlines()
    start = one(i for i, line in enumerate(lines) if line == 'Packages:')
    block = []
    for line in lines[start+1:]:
        if not line.strip():
            continue
        if not line.startswith(' '):
            break
        block.append(line)
    check(block and re.fullmatch(r'  Package \['+re.escape(package)+r'\] \([0-9a-fA-F]+\):',
                                 block[0]) and all(x.startswith('    ') for x in block[1:]),
          '包记录缺失或重复')
    app = one(field for line in block for field in line.split()
              if re.match(r'^(appId|userId|uid)=', field))
    check(any(line.startswith('    '+app) for line in block), '应用编号位置不符')
    check(re.fullmatch(r'(appId|userId)=[1-9][0-9]*', app), '应用编号不明确')
    uid = int(match[1])
    # Android UserHandle.PER_USER_RANGE splits the uid; no assumed app-id band.
    check(divmod(uid, 100000) == (int(current), int(app.split('=')[1])), '用户与应用编号冲突')
    users = {}
    active = None
    stamps = []
    for line in block:
        if re.match(r'^\s*User\b', line):
            header = re.fullmatch(r'    User ('+_NUMBER+r'): (.+)', line)
            check(header and header[1] not in users, '用户记录不明确')
            active = header[1]
            fields = [x for x in header[2].split() if x.startswith('installed')]
            check(fields in (['installed=true'], ['installed=false']), '安装状态不明确')
            users[active] = fields == ['installed=true']
        elif line.strip().startswith('firstInstallTime=') and (line.startswith('    first') or active == current):
            stamps.append(line.strip().split('=', 1)[1])
        else:
            check(not re.search(r'\binstalled\s*=', line), '额外安装记录')
    check(users.get(current) is True, '当前用户未安装')
    if package == HOST:
        return uid, None
    check(sum(users.values()) == 1 and
          [x.strip().split()[0] for x in block if x.strip().startswith('versionCode=')] == ['versionCode=1']
          and [x.strip() for x in block if x.strip().startswith('versionName=')] == ['versionName=1.0'],
          '夹具多用户或版本冲突')
    return uid, _timestamp(one(stamps))


def installation_sha256(apk_sha256, user, host_uid, uid, path, stamp):
    """Bind the two verified package reads without persisting the raw path or time."""
    check(isinstance(apk_sha256, str) and re.fullmatch('[0-9a-f]{64}', apk_sha256)
          and isinstance(user, str) and re.fullmatch(_NUMBER, user)
          and all(type(n) is int and n > 0 and str(n // 100000) == user for n in (host_uid, uid))
          and host_uid != uid and isinstance(path, str) and re.fullmatch(_BASE_APK, path)
          and type(stamp) is datetime and stamp.tzinfo is None and not stamp.microsecond,
          '夹具安装身份不完整')
    fields = dict(package=PROBE, apk_sha256=apk_sha256, user=user, host_uid=host_uid,
                  uid=uid, path=path, firstInstallTime=stamp.isoformat(sep=' '))
    return sha256(canonical(fields)).hexdigest()


def matches_installation(receipt, apk_sha256, user, host_uid, uid, path, stamp):
    """Compare evidence only. A receipt cannot establish ownership or allow removal."""
    try:
        digest = installation_sha256(apk_sha256, user, host_uid, uid, path, stamp)
    except Blocked:
        return False
    return (isinstance(receipt, dict) and receipt.get('sha256') == apk_sha256
            and receipt.get('absent_before') is True and receipt.get('installed') is True
            and receipt.get('uid_verified') is True
            and type(receipt.get('host_uid')) is int and receipt['host_uid'] == host_uid
            and type(receipt.get('uid')) is int and receipt['uid'] == uid
            and receipt.get('installation_sha256') == digest)


class Fixture:
    def __init__(self, phone, apk_path, expected_sha):
        check(isinstance(expected_sha, str) and re.fullmatch('[0-9a-f]{64}', expected_sha),
              '缺少夹具构建摘要')
        self._phone = phone
        self._serial = self._user = self._host = None
        self._apk = Path(apk_path)
        self._digest = expected_sha
        self._identity = None
        self.owned = self.uncertain = False
        self.receipt = dict(sha256=expected_sha, uid=None, uid_verified=False, absent_before=False,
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

    def _current(self):
        value = self._shell('am', 'get-current-user')
        check(re.fullmatch(_NUMBER, value) and self._user in (None, value), '当前用户变化')
        self._user = value
        return value

    def _identity_for(self, package):
        current = self._current()
        listing = self._shell('pm', 'list', 'packages', '-U', '--user', current, package)
        dump = self._shell('dumpsys', 'package', package)
        self._current()
        return package_identity(package, current, listing, dump)

    def _primary(self):
        host, _ = self._identity_for(HOST)
        check(self._host in (None, host), '宿主身份变化')
        self._host = host
        self.receipt['host_uid'] = host

    def _absence(self):
        self._primary()
        check(not self._shell('pm', 'list', 'packages', '-u', '--user', self._user, PROBE)
              and self._shell('dumpsys', 'package', PROBE) == 'Unable to find package: '+PROBE,
              '夹具安装或保留记录未排除')
        self._current()

    def absent(self):
        check(not self.uncertain and self._identity is None, '夹具状态不允许安装')
        if self._serial is None:
            self._serial = self._phone.serial
        self._absence()
        self.receipt['absent_before'] = True

    def _clock(self):
        return _timestamp(self._shell('date', '+%Y-%m-%dT%H:%M:%S').replace('T', ' '))

    def _installed(self):
        self._primary()
        uid, stamp = self._identity_for(PROBE)
        check(uid != self._host, '夹具与宿主 UID 冲突')
        # Only a single base APK is produced by fixtures/clone_probe.
        location = self._shell('pm', 'path', '--user', self._user, PROBE)
        check(location.startswith('package:'), '夹具位置回执无效')
        path = location[len('package:'):]
        check(re.fullmatch(_BASE_APK, path), '夹具安装位置未确认')
        check(self._shell('sha256sum', path) == self._digest + '  ' + path,
              '已安装夹具与构建摘要不符')
        component = self._shell('cmd', 'package', 'resolve-activity', '--brief', '--user',
                                self._user, '-a', 'android.intent.action.MAIN', '-c',
                                'android.intent.category.LAUNCHER', '-p', PROBE)
        check(component.splitlines()[-1:] in ([PROBE+'/.MainActivity'],
                                              [PROBE+'/'+PROBE+'.MainActivity']),
              '夹具启动入口不符')
        self._current()
        return uid, path, stamp

    def install(self):
        try:
            apk = self._apk.read_bytes()
        except OSError:
            raise Blocked('无法读取夹具') from None
        check(apk and sha256(apk).hexdigest() == self._digest, '夹具摘要不符')
        self.absent()  # Repeat after the pre-install picker scan.
        start = self._clock()
        self._current()
        self.uncertain = True
        # -R disables implicit replacement. Stream the exact hashed bytes
        # without staging a file or reopening a potentially changed path.
        check(self._shell('pm', 'install', '-R', '--user', self._user, '-S', str(len(apk)),
                          data=apk) == 'Success', '夹具安装未确认')
        end = self._clock()
        identity = self._installed()
        check(start <= identity[2] <= end and self._installed() == identity, '安装复核不一致')
        digest = installation_sha256(self._digest, self._user, self._host, *identity)
        self._identity = identity
        self.receipt.update(uid=identity[0], uid_verified=True, installed=True, installation_sha256=digest)
        self.owned = True
        self.uncertain = False

    def check(self):
        check(self.owned and not self.uncertain, '未确认本轮夹具归属')
        self.uncertain = True
        check(self._installed() == self._identity and matches_installation(
            self.receipt, self._digest, self._user, self._host, *self._identity), '本轮夹具身份已变化')
        self.uncertain = False

    def remove(self):
        self.check()
        self.uncertain = True
        check(self._shell('pm', 'uninstall', '--user', self._user, '--versionCode', '1',
                          PROBE) == 'Success', '夹具卸载未确认')
        self._absence()
        self.receipt.update(removed=True, absent_after=True)
        self.owned = self.uncertain = False
