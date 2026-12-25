"""Real Appium transport shared by capture and workbench tasks. No ADB UI actions."""
import base64
import http.client
import json
import os
import re
import struct
import subprocess
import time
import xml.etree.ElementTree as ET
import zlib
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from .common import put as dump, read as load, sha as digest, require
from .screen import DRIFT_CATEGORIES, drift_categories, interpret, navigation_view, dismiss_update


LAUNCH_WAIT_MS = 1350
OBSERVATION_WAIT_MS = 240
STABILITY_WAIT_MS = 340
OBSERVATION_RETRY_MS = 1100
RESAMPLE_IDLE_MS = 150
# Only a slow, still moving launch can use contiguous windows within
# the spare observation. Cap both admissions and cumulative rejected time.
ROLL_MIN_MS = 2 * STABILITY_WAIT_MS
ROLL_LIMIT = 3
ROLL_BUDGET_MS = 30_000
ROLL_FIELDS = ('text', 'description', 'policy')
SETTINGS = '/appium/settings'
CAPTURE_REASONS = {
    'launch_status': '启动应答明确返回错误或超时，未继续读取界面',
    'assistants': '设备端采集助手未通过核验，未发起本次建会',
    'foreground': '前台应用与目标不一致，已停止采集',
    'tree': '界面结构无法归属到单一目标应用，已停止采集',
    'barrier': '截图前检测到阻断界面，已停止采集',
    'post_barrier': '截图后检测到阻断界面，已丢弃本次采样',
    'drift': '截图前后页面状态不一致，已丢弃不匹配的采样',
    'pre_action': '操作前无法确认原页面和目标控件仍满足条件，未执行本次操作',
    'invalid': '无法确认页面或状态，已停止采集',
}


class OutsideTarget(RuntimeError):
    """Only a fixed category may cross the sample's privacy boundary."""

    def __init__(self, code='invalid', *, changes=()):
        self.changes = ('unknown',)
        if code == 'drift' and isinstance(changes, tuple) and changes:
            # Reconstruct using trusted constants. No input value reaches the log.
            fixed = tuple(key for key in DRIFT_CATEGORIES if key in changes)
            if changes == fixed and 'unknown' not in fixed:
                self.changes = fixed
        self.code = code if code in CAPTURE_REASONS else 'invalid'
        self.retry_spent = True
        super().__init__(CAPTURE_REASONS[self.code])


def target_tree(xml, package):
    packages = {n.get('package') for n in ET.fromstring(xml).iter() if n.get('package')}
    return packages == {package}


def _all_risk(view):
    return view.choices and all(c['reason'] in (
        '风险操作或涉及数据变更', '上层控件有风险', '受阻 · 登录、验证码或授权') for c in view.choices)


def _policies(view):
    return [(c['kind'], c['reason']) for c in view.choices]


def valid_foreground_check(check):
    if type(check) is dict and set(check) == {'stage', 'index', 'focus'}:
        return (type(check['stage']) is str and check['stage'] in ('handoff', 'paired_return', 'precheck')
                and type(check['focus']) is str and check['focus'] in FOCUS_LABELS
                and type(check['index']) is int and 1 <= check['index'] <= FOCUS_ATTEMPTS
                and (check['stage'] != 'precheck' or check['index'] == 1)
                and (check['stage'] != 'handoff' or check['focus'] not in ('pending', 'outside')
                     or check['index'] == FOCUS_ATTEMPTS))
    return (type(check) is dict and set(check) == {'stage', 'index'}
            and type(check['stage']) is str and check['stage'] in ('before_source', 'after_source', 'after_pair', 'before_pair')
            and (check['stage'] != 'before_pair' or check['index'] == 1)
            and type(check['index']) is int and 1 <= check['index'] <= 6)


def valid_rolls(rows):
    """Intermediate rejected pairs, never an action, evidence or a locator."""
    return (type(rows) is list and 1 <= len(rows) <= ROLL_LIMIT
            and all(type(r) is dict and set(r) == {'ms', 'changes'}
                    and type(r['ms']) is int and ROLL_MIN_MS <= r['ms'] < ROLL_BUDGET_MS
                    and type(r['changes']) is list and r['changes']
                    and r['changes'] == [k for k in ROLL_FIELDS if k in r['changes']]
                    for r in rows)
            and sum(r['ms'] for r in rows) < ROLL_BUDGET_MS)


def valid_diagnostic(data, checks):
    """Closed schema for two rejected launch pairs. No labels or frame data."""
    if not (isinstance(data, dict) and set(data) in ({'windows_ms'}, {'windows_ms', 'inventory'})
            and isinstance(checks, list) and len(checks) == 2):
        return False
    windows = data['windows_ms']
    if not (isinstance(windows, list) and len(windows) == 2
            and all(type(ms) is int and 0 <= ms <= 1_200_000 for ms in windows)):
        return False
    if 'inventory' not in data:
        return True
    counts = data['inventory']
    return (isinstance(counts, dict) and set(counts) == {'reads', 'controls', 'repeated', 'navigable'}
            and all(type(n) is int for n in counts.values())
            and 2 <= counts['reads'] <= 5
            and 0 <= counts['navigable'] <= counts['repeated'] <= counts['controls'] <= 10_000
            and all(isinstance(row, list) and row and
                    all(key in ('text', 'description', 'policy') for key in row) for row in checks))


MAX_PNG_BYTES = 16 * 1024 * 1024
MAX_XML_BYTES = 4_000_000
MAX_IMAGE_B64 = 4 * ((MAX_PNG_BYTES + 2) // 3)
# Two XML documents, at most six JSON escape bytes per original byte.
MAX_PAIR_REPLY = 12 * MAX_XML_BYTES + MAX_IMAGE_B64 + 1024
PAIR_SCRIPT = 'mobile: atwCapturePair'
PAIR_FIELDS = {'schema', 'request_id', 'before', 'after', 'image',
               'interval_ms', 'bitmap_ms', 'encode_ms'}


def valid_device_pairs(rows):
    """One initial read, one spare and at most ROLL_LIMIT new windows."""
    return (type(rows) is list and 1 <= len(rows) <= ROLL_LIMIT + 2
            and all(type(row) is dict and set(row) ==
                    {'host_ms', 'interval_ms', 'bitmap_ms', 'encode_ms', 'matched'}
                    and type(row['matched']) is bool
                    and (not row['matched'] or i == len(rows) - 1)
                    and all(type(row[k]) is int for k in row if k != 'matched')
                    and 0 <= row['host_ms'] <= 1_200_000
                    and 0 <= row['bitmap_ms'] <= row['interval_ms'] <= 30_000
                    and 0 <= row['encode_ms'] <= 90_000
                    and row['interval_ms'] + row['encode_ms'] <= row['host_ms'] + 2
                    for i, row in enumerate(rows)))


def _pair_object(items):
    keys = {k for k, _ in items}
    if len(keys) != len(items) or keys not in ({'value'}, PAIR_FIELDS):
        raise OutsideTarget()
    return dict(items)


def _pair_response(response):
    # Check the W3C envelope before generic JSON parsing could hide a duplicate
    # key or echo the driver's error body. Bound even chunked replies.
    length = response.length
    if response.status != 200 or (length is not None and not 0 < length <= MAX_PAIR_REPLY):
        raise OutsideTarget()
    raw = response.read(MAX_PAIR_REPLY + 1)
    if (type(raw) is not bytes or not 0 < len(raw) <= MAX_PAIR_REPLY
            or length is not None and len(raw) != length):
        raise OutsideTarget()
    envelope = json.loads(raw.decode(), object_pairs_hook=_pair_object)
    if (type(envelope) is not dict or set(envelope) != {'value'}
            or type(envelope['value']) is not dict or set(envelope['value']) != PAIR_FIELDS):
        raise OutsideTarget()
    return envelope['value']


def _device_view(xml, target, barrier):
    if (type(xml) is not str or not xml or len(xml) > MAX_XML_BYTES
            or len(xml.encode()) > MAX_XML_BYTES or '<!' in xml or '\x00' in xml):
        raise OutsideTarget()
    parser = ET.XMLPullParser(events=('start', 'end'))
    parser.feed(xml)
    parser.close()
    depth = count = 0
    for event, node in parser.read_events():
        if event == 'end':
            depth -= 1
            continue
        depth += 1
        count += 1
        if (depth > 256 or count > 50_000 or node.tag.startswith('{')
                or (count == 1 and node.tag != 'hierarchy')
                or node.get('package', target if count == 1 else None) != target
                or node.get('password', '').lower() == 'true'
                or (node.text or '').strip() or (node.tail or '').strip()):
            raise OutsideTarget('tree')
    if count < 2 or depth:
        raise OutsideTarget('tree')
    view = navigation_view(xml, target, target)
    if view.barrier:
        raise OutsideTarget(barrier)
    if not view.page or not view.state:
        raise OutsideTarget()
    return view


def _decode_pair(data, target, request, elapsed_ms):
    if (type(data) is not dict or set(data) != PAIR_FIELDS
            or type(data['schema']) is not int or data['schema'] != 1
            or data['request_id'] != request):
        raise OutsideTarget()
    row = dict(host_ms=elapsed_ms, interval_ms=data['interval_ms'],
               bitmap_ms=data['bitmap_ms'], encode_ms=data['encode_ms'], matched=False)
    if not valid_device_pairs([row]):
        raise OutsideTarget()
    before = _device_view(data['before'], target, 'barrier')
    after = _device_view(data['after'], target, 'post_barrier')
    encoded = data['image']
    if type(encoded) is not str or len(encoded) > MAX_IMAGE_B64:
        raise OutsideTarget()
    png = base64.b64decode(encoded, validate=True)
    if not valid_screenshot(png) or base64.b64encode(png).decode() != encoded:
        raise OutsideTarget()
    row['matched'] = before.state == after.state
    return data['before'], before, png, after, row


def _inflate(data, limit):
    decoder = zlib.decompressobj()
    try:
        raw = decoder.decompress(data, limit + 1)
    except zlib.error:
        return b''
    if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail or len(raw) > limit:
        return b''
    return raw


def valid_screenshot(png):
    """Check static 8-bit Android screenshots, including grayscale test frames.

    Keep this within the audited blind runtime. Unlike page_png's RGB-only
    format, Android screenshots may include color and density information.
    """
    if (type(png) is not bytes or len(png) > MAX_PNG_BYTES
            or not png.startswith(b'\x89PNG\r\n\x1a\n')):
        return False
    data = memoryview(png)
    pos, parts, metadata = 8, [], set()
    while pos + 12 <= len(data):
        size, tag = struct.unpack_from('>I4s', data, pos)
        end = pos + 8 + size
        if end + 4 > len(data) or zlib.crc32(data[pos+4:end]) != struct.unpack_from('>I', data, end)[0]:
            return False
        chunk = data[pos+8:end]
        if pos == 8:
            if tag != b'IHDR' or size != 13:
                return False
            width, height, depth, color, compression, filtering, interlace = struct.unpack('>IIBBBBB', chunk)
            channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(color)
            if (not channels or depth != 8 or compression or filtering or interlace
                    or not 0 < width <= 8192 or not 0 < height <= 8192 or width * height > 12_000_000):
                return False
            stride = 1 + width * channels
        elif tag == b'IDAT':
            if len(parts) >= 4096:
                return False
            parts.append(chunk)
        elif tag == b'IEND':
            if not parts or size or end + 4 != len(data):
                return False
            raw = _inflate(b''.join(parts), stride * height)
            # At 8 bits all scanline filters 0..4 are invertible for every
            # byte string of the right length. No pixel conversion is needed.
            return len(raw) == stride * height and max(raw[::stride]) <= 4
        elif parts or tag in metadata:
            return False
        elif tag == b'iCCP':
            if b'sRGB' in metadata or size > 4 * 1024 * 1024:
                return False
            name, _, profile = bytes(chunk).partition(b'\0')
            if not 1 <= len(name) <= 79 or not profile.startswith(b'\0'):
                return False
            icc = _inflate(profile[1:], 4 * 1024 * 1024)
            if len(icc) < 132 or icc[36:40] != b'acsp' or int.from_bytes(icc[:4], 'big') != len(icc):
                return False
            metadata.add(tag)
        else:
            sizes = {b'sRGB': 1, b'sBIT': channels, b'pHYs': 9, b'cHRM': 32, b'gAMA': 4, b'cICP': 4}
            if (sizes.get(tag) != size or tag == b'sRGB' and (chunk[0] > 3 or b'iCCP' in metadata)
                    or tag == b'sBIT' and not all(1 <= n <= 8 for n in chunk)
                    or tag == b'pHYs' and chunk[8] > 1 or tag == b'gAMA' and not any(chunk)):
                return False
            metadata.add(tag)
        pos = end + 4
    return False


W3C = "element-6066-11e4-a52e-4f735466cecf"
MAIN = "android.intent.action.MAIN"
LAUNCHER = "android.intent.category.LAUNCHER"


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def adb(*args):
    p = subprocess.run([os.environ.get("AT01_ADB", "adb"), *args],
                       capture_output=True, timeout=45, text=True)
    require(p.returncode == 0, f"ADB 诊断失败，退出码 {p.returncode}")
    return p.stdout.strip()



def identify(package):
    require(re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+', package), '无效的应用包名')
    serials = [parts[0] for row in adb("devices", "-l").splitlines()
               if len(parts := row.split()) > 1 and parts[1] == "device"]
    serial = os.environ.get("ANDROID_SERIAL")
    if not serial and len(serials) == 1:
        serial = serials[0]
    require(serial in serials, "未选定唯一在线设备，请核对现有 ADB 连接")
    def read(*cmd):
        return adb("-s", serial, "shell", *cmd)
    model = read("getprop", "ro.product.model")
    sdk = read("getprop", "ro.build.version.sdk")
    require(model and sdk and model == os.environ.get("AT01_MODEL", model), "设备机型不一致")
    info = read("dumpsys", "package", package)
    version = re.search(r"\bversionName=([^\s]+)", info)
    build = re.search(r"\bversionCode=(\d+)", info)
    require(version and build, "目标未安装或版本无法解析")
    result = read("cmd", "package", "resolve-activity", "--brief", "-a", MAIN, "-c", LAUNCHER, "-p", package)
    entry = next((s.strip() for s in result.splitlines() if s.strip().startswith(package + "/")), "")
    require(re.fullmatch(re.escape(package)+r"/[A-Za-z0-9_.$]+", entry), "无法解析启动入口")
    return serial, dict(model=model, sdk=sdk, app_version=version[1],
                        version_code=build[1], activity=entry, package=package)


class RemoteError(RuntimeError):
    # Keep the existing printable diagnostic, but never reconstruct protocol
    # fields by splitting it. No extra raw message or response is retained.
    complete_unknown_error = False

    @classmethod
    def from_response(cls, status, detail):
        code = detail.get("error", "")
        message = detail.get("message", "Appium error")
        err = cls(f"{status} {code}: {str(message)[:420]}")
        err.complete_unknown_error = (status == 500 and code == "unknown error"
                                      and isinstance(message, str) and len(message) < 420)
        return err


def rpc(method, path, body=None, timeout=20):
    c = http.client.HTTPConnection("127.0.0.1", int(os.getenv("AT01_APPIUM_PORT", "4723")), timeout)
    try:
        content = None if body is None else json.dumps(body, ensure_ascii=False).encode()
        c.request(method, path, content, {"Content-Type": "application/json; charset=utf-8"})
        r = c.getresponse()
        if method == 'POST' and path.endswith('/execute/sync') and (body or {}).get('script') == PAIR_SCRIPT:
            return _pair_response(r)
        payload = json.loads(r.read())
        value = payload.get("value")
        if not 200 <= r.status < 300 or isinstance(value, dict) and value.get("error"):
            detail = value if isinstance(value, dict) else {}
            raise RemoteError.from_response(r.status, detail)
        return value
    finally:
        c.close()


def xpath_value(v):
    if "'" not in v:
        return "'" + v + "'"
    return "concat(" + ", \"'\", ".join("'" + a + "'" for a in v.split("'")) + ")"


def release(folder):
    # The only session we may delete is the one returned by our POST, recorded locally.
    path = Path(folder) / "session.private.json"
    if not path.exists():
        return "not_created"
    info = load(path)
    if info.get("closed"):
        return "confirmed"
    if not info.get("id"):
        return "unknown"
    try:
        rpc("DELETE", "/session/" + quote(info["id"], safe=""), timeout=40)
    except RemoteError as ex:
        if "invalid session id" not in str(ex).lower():
            raise
    dump(path, {"closed": True, "at": now()})
    return "confirmed"


# Only the reviewed, separately installed paired-v1 services can handle
# these commands. Never auto-install, downgrade to the default server or
# create a session marker on a missing or stale installation.
CAPTURE_HELPER = 'dev.workbench.uiautomator2.server'
CAPTURE_APKS = {
    CAPTURE_HELPER: 'ddd516f0a8ad28c371b4f38efa8d1931a1a3d26e866da1fb842e1bb88956b109',
    CAPTURE_HELPER+'.test': '3cb6f7ba3b93da83d5464f8ba086061fc0f5eb532540fc181960cb1d707cf0ce'
}


def require_capture_assistants(serial, guard):
    def read(*args):
        guard()
        try:
            return adb('-s', serial, 'shell', *args)
        except (RuntimeError, OSError, subprocess.SubprocessError, UnicodeError):
            raise OutsideTarget('assistants') from None

    def check(ok):
        if not ok:
            raise OutsideTarget('assistants')

    user = read('am', 'get-current-user')
    check(re.fullmatch('[0-9]+', user))
    for package, expected in CAPTURE_APKS.items():
        location = read('pm', 'path', '--user', user, package)
        check(re.fullmatch(r'package:/data/app/[A-Za-z0-9_+~=/.-]+/base[.]apk', location)
              and '..' not in location)
        path = location.removeprefix('package:')
        check(read('sha256sum', path).split() == [expected, path])
    expected = ('instrumentation:' + CAPTURE_HELPER + '.test/androidx.test.runner.AndroidJUnitRunner '
                '(target=' + CAPTURE_HELPER + ')')
    check(read('pm', 'list', 'instrumentation', CAPTURE_HELPER) == expected)
    check(read('am', 'get-current-user') == user)
    return user


# Only the focus owner and resumed activity from the default display are
# compared, on the phone. No other component, task id or title is returned.
# The two service dumps are consecutive observations, not an atomic snapshot.
FOCUS_LABELS = {
    'outside': '焦点窗口和顶层活动均未指向目标',
    'window': '顶层活动属于目标，焦点窗口不属于目标',
    'activity': '焦点窗口属于目标，顶层活动不属于目标',
    'pending': '窗口焦点或顶层活动尚未就绪',
    'unknown': '无法唯一核实默认显示、用户或前台归属',
    'deadline': '等待前台归属超时',
}
# Use the same six observations. A fixed short gap used to exhaust the
# observation count well before a slow Android launch could transfer focus.
HANDOFF_GAPS_MS = (250, 500, 1000, 2000, 3000)
HANDOFF_SECONDS = 12
FOCUS_SECONDS = 6
FOCUS_ATTEMPTS = len(HANDOFF_GAPS_MS) + 1
LAUNCH_REPLIES = {'empty': '无原生状态', 'other': '状态未识别', 'ok': '返回成功状态',
                  'timeout': '返回超时状态', 'error': '返回错误状态'}


def _launch_reply(result):
    # An RPC response does not establish Android foreground ownership. Keep
    # only exact, fixed status categories, never raw output or component IDs.
    if result is None or result == '':
        return 'empty'
    if type(result) is dict:
        value = result.get('status')
    elif type(result) is str:
        rows = re.findall(r'(?im)^[ \t]*status:[ \t]*([^\r\n]+)', result)
        value = rows[0] if len(rows) == 1 else None
    else:
        value = None
    value = value.strip().lower() if type(value) is str else None
    return value if value in ('ok', 'timeout', 'error') else 'other'


def valid_handoff_trace(trace, check):
    if (not valid_foreground_check(check) or check['stage'] != 'handoff'
            or type(trace) is not dict or set(trace) != {'reply', 'samples'}
            or type(trace['reply']) is not str or trace['reply'] not in ('ok', 'empty', 'other')
            or type(trace['samples']) is not list or len(trace['samples']) != check['index']):
        return False
    previous = 0
    for i, row in enumerate(trace['samples']):
        if (type(row) is not dict or set(row) != {'ms', 'focus'} or type(row['ms']) is not int
                or type(row['focus']) is not str or row['focus'] not in FOCUS_LABELS):
            return False
        end = row['ms']
        if row['focus'] == 'deadline':
            if end != HANDOFF_SECONDS * 1000:
                return False
        elif end < previous + (HANDOFF_GAPS_MS[i-1] if i else 0) or end >= HANDOFF_SECONDS * 1000:
            return False
        if i+1 < check['index'] and row['focus'] not in ('pending', 'outside'):
            return False
        previous = end
    return trace['samples'][-1]['focus'] == check['focus']


def _focus_command(package, user):
    if not (isinstance(package, str) and re.fullmatch(
            r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+', package)
            and isinstance(user, str) and re.fullmatch('[0-9]+', user)):
        raise ValueError('invalid scope')
    # Adapt the on-device filtering in peer_observation to a validated
    # package and user. Android provides toybox sed, not necessarily awk.
    pkg = package.replace('.', r'\.')
    def project(service, display, key, kind, field):
        prefix = r'^[[:space:]]*' + key + '='
        token = prefix + kind + r'\{[[:xdigit:]]+[[:space:]]+u' + user + '[[:space:]]+'
        component = r'/[A-Za-z0-9_.$]+'
        end = (r'\}[[:space:]]*$' if field == 'W' else r'([[:space:]]+t[0-9]+)?\}[[:space:]]*$')
        splash = (rf's|{token}Splash Screen {pkg}\}}[[:space:]]*$|WN|p' if field == 'W' else '')
        # Select just the expected keys, then reduce even malformed records
        # to fixed codes. Extra displays or duplicate fields fail closed.
        return f"""dumpsys {service} | sed -n -E '
/^[[:space:]]*{display}[0-9]+/ {{
 s|^[[:space:]]*{display}0([^0-9].*)?$|{field}D|p
 s|^[[:space:]]*{display}.*$|{field}X|p
}}
/{prefix}/ {{
 s|{prefix}null[[:space:]]*$|{field}N|p
 {splash}
 s|{token}{pkg}{component}{end}|{field}T|p
 s|{token}[A-Za-z][A-Za-z0-9_.]*{component}{end}|{field}O|p
 s|{prefix}.*$|{field}X|p
}}' || exit 42"""
    check = f'[ "$(am get-current-user)" = "{user}" ] || exit 41'
    return '\n'.join(('set -o pipefail || exit 40', check,
        project('window displays', 'Display: mDisplayId=', 'mCurrentFocus', 'Window', 'W'),
        project('activity activities', 'Display #', 'topResumedActivity', 'ActivityRecord', 'A'),
        check))


def focus_snapshot(serial, package, user, timeout):
    if not serial or timeout <= 0:
        return 'unknown'
    try:
        command = _focus_command(package, user)
        result = subprocess.run([os.environ.get('AT01_ADB', 'adb'), '-s', serial, 'shell', command],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout)
        if result.returncode:
            return 'unknown'
        # Android can omit topResumedActivity entirely during transfer.
        # An absent record can only delay a launch, never permit a read.
        if re.fullmatch(rb'WD\nW[TON]\nAD\n', result.stdout):
            return 'pending'
        match = re.fullmatch(rb'WD\nW([TON])\nAD\nA([TON])\n', result.stdout)
        if not match:
            return 'unknown'
        window, activity = match.groups()
        if b'N' in (window, activity):
            return 'pending'
        if window == b'T':
            return 'ready' if activity == b'T' else 'activity'
        return 'window' if activity == b'T' else 'outside'
    except (OSError, ValueError, subprocess.SubprocessError):
        return 'unknown'


class Phone:
    def __init__(self, folder, guard=lambda: None, *, interpreter=interpret):
        self.folder = Path(folder)
        self.guard = guard
        self.retry_guard = guard
        self._retrying = False
        self._resampling = False
        self.interpret = interpreter
        self.scoped = interpreter is navigation_view
        self.paired = self.scoped and os.getenv('ATW_CAPTURE_MODE') == 'paired-v1'
        self.device_pairs = []
        self._paired_owner = None
        self._capture_user = None
        self._launch_seen = self._first_ack = self._handoff = False
        self._launched = self._settling = False
        self._reply_kind = 'other'
        self._dismiss_source = None
        self.route = None
        self.details = {}
        self.serial = ""

    def _check_mode(self):
        if ((self.scoped or self.paired)
                and (not self.scoped or self.interpret is not navigation_view
                     or os.getenv('ATW_CAPTURE_MODE', '') != ('paired-v1' if self.paired else ''))):
            raise OutsideTarget()
        if self._paired_owner and self._paired_owner != (self.route, self.package):
            raise OutsideTarget()

    def connect(self, target):
        self._check_mode()
        self.guard()
        self.serial, self.details = identify(target['package'])
        require(self.details == target, "应用版本或设备发生改变")
        self.package = target['package']
        self.guard()
        ready = rpc("GET", "/status", timeout=5)
        require(ready.get("ready", False), "Appium 未就绪")
        caps = {"platformName": "Android", "appium:automationName": "UiAutomator2",
                "appium:udid": self.serial, "appium:appPackage": self.package,
                "appium:appActivity": self.details["activity"].split("/", 1)[1],
                "appium:noReset": True, "appium:fullReset": False,
                "appium:autoLaunch": False, "appium:autoGrantPermissions": False,
                "appium:preservePlatformPolicy": True,
                "appium:skipDeviceInitialization": True, "appium:skipUnlock": True,
                "appium:skipLogcatCapture": True, "appium:disableWindowAnimation": False,
                "appium:shouldTerminateApp": False,
                "appium:disableSuppressAccessibilityService": True,
                "appium:newCommandTimeout": 60}
        if self.paired:
            caps['appium:skipServerInstallation'] = True
            self._capture_user = require_capture_assistants(self.serial, self.guard)
        self.guard()
        marker = self.folder / "session.private.json"
        dump(marker, {"creating": now()})
        try:
            value = rpc("POST", "/session", {"capabilities": {"alwaysMatch": caps}}, timeout=90)
        except (ConnectionRefusedError, RemoteError) as exc:
            # An error response after a POST cannot rule out a live session.
            if not self.scoped or isinstance(exc, ConnectionRefusedError):
                marker.unlink(missing_ok=True)
            raise
        sid = value["sessionId"]
        require(isinstance(sid, str) and sid, "建会话未取得有效回执")
        self.route = "/session/" + quote(sid, safe="")
        dump(marker, {"id": sid, "at": now()})
        if self.paired:
            self._paired_owner = (self.route, self.package)
        self.details["session_alias"] = digest(sid.encode())[:18]
        return self.details

    def cmd(self, method, suffix, body=None):
        self.guard()
        pair = suffix == '/execute/sync' and (body or {}).get('script') == PAIR_SCRIPT
        if pair and not self.paired:
            raise OutsideTarget()
        if self._retrying and (method == 'GET' or suffix == SETTINGS or pair):
            self.retry_guard()
        self._check_mode()
        timeout = 120 if pair else 90 if suffix == '/screenshot' else 45
        try:
            return rpc(method, self.route + suffix, body, timeout=timeout)
        except TimeoutError as exc:
            if pair:
                raise OutsideTarget() from None
            raise TimeoutError(f'{method} {suffix} 等待超过 {timeout} 秒') from exc
        except Exception:
            if pair:
                raise OutsideTarget() from None
            raise

    def action(self, action, suffix, body):
        self.guard()
        trace = self.folder / "actions.json"
        events = load(trace) if trace.exists() else []
        event = dict(action=action, requested_at=now())
        events.append(event)
        dump(trace, events)
        try:
            self.guard()
        except BaseException:
            event["cancelled_before_send"] = True
            dump(trace, events)
            raise
        event["sent_at"] = now()
        try:
            result = self.cmd("POST", suffix, body)
            if self.scoped and action == 'scroll':
                require(type(result) is bool, '驱动未确认滚动结果')
                event['can_scroll_more'] = result
            event["acknowledged"] = True
            return result
        finally:
            event["ended_at"] = now()
            dump(trace, events)

    def front(self):
        return self.cmd("GET", "/appium/device/current_package")

    def start(self):
        first = self.paired and not self._launch_seen
        self._launch_seen = True
        self._first_ack = False
        reply = self.action("launch", "/execute/sync", {"script": "mobile: startActivity", "args": [
            {"component": self.details["activity"], "action": MAIN, "categories": [LAUNCHER],
             "stop": True, "wait": True}]})
        self._reply_kind = _launch_reply(reply)
        self._first_ack = first
        self._launched = self.paired

    def _check_window(self, stage, index=1):
        # Only the initial transfer of focus can wait. Once acquired, any
        # loss, ambiguous response or transport failure is terminal.
        handoff = stage == 'handoff'
        start = time.monotonic()
        limit = HANDOFF_SECONDS if handoff else FOCUS_SECONDS
        samples = []
        for attempt in range(1, FOCUS_ATTEMPTS + 1):
            self.retry_guard()
            self._check_mode()
            elapsed = time.monotonic() - start
            if elapsed < limit:
                status = focus_snapshot(self.serial, self.package, self._capture_user, limit - elapsed)
                self.retry_guard()
                self._check_mode()
                elapsed = time.monotonic() - start
                if elapsed < limit and status == 'ready':
                    return
                if type(status) is not str or status not in FOCUS_LABELS or status == 'deadline':
                    status = 'unknown'
            if elapsed >= limit:
                status = 'deadline'
            samples.append(dict(ms=min(int(elapsed * 1000), limit * 1000), focus=status))
            if not handoff or status not in ('pending', 'outside') or attempt == FOCUS_ATTEMPTS:
                break
            # Keep polling the stop, owner and task budget during long gaps.
            until = min(start + limit, start + elapsed + HANDOFF_GAPS_MS[attempt-1]/1000)
            for _ in range(HANDOFF_GAPS_MS[attempt-1]//250):
                remaining = until - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(.250, remaining))
                self.retry_guard()
                self._check_mode()
        fail = OutsideTarget('foreground')
        fail.foreground_check = dict(stage=stage, index=attempt if handoff else index, focus=status)
        if handoff:
            fail.handoff_trace = dict(reply=self._reply_kind, samples=samples)
        raise fail

    def source(self):
        if self.scoped:
            return self._scoped_source()[0]
        xml = self.cmd("GET", "/source")
        ET.fromstring(xml)
        return xml

    def _scoped_source(self, barrier_code=None, *, probe_index=None):
        # The final foreground check follows parsing. With no intervening wait
        # or RPC, it can also guard the next screenshot. Conversely, the first
        # check here guards the screenshot that immediately preceded this read.
        self.require_foreground('before_source', probe_index)
        xml = self.cmd("GET", "/source")
        self._source_received_ns = time.monotonic_ns()
        if self.paired:
            try:
                view = _device_view(xml, self.package, barrier_code or 'barrier')
            except OutsideTarget:
                raise
            except Exception:
                raise OutsideTarget() from None
        else:
            try:
                if not target_tree(xml, self.package):
                    raise OutsideTarget('tree')
            except (ET.ParseError, TypeError, ValueError, LookupError):
                raise OutsideTarget() from None
            view = self.interpret(xml, self.package, self.package) if barrier_code else None
        try:
            self.require_foreground('after_source', probe_index)
        except (TimeoutError, ConnectionError, RemoteError):
            # A late timeout cannot erase an already observed barrier.
            if view and view.barrier:
                raise OutsideTarget(barrier_code) from None
            raise
        if view is not None:
            if view.barrier:
                raise OutsideTarget(barrier_code)
            if not view.page or not view.state:
                raise OutsideTarget()
        return xml, view

    def require_foreground(self, stage=None, index=None):
        if self.front() != self.package:
            failure = OutsideTarget('foreground')
            if self.paired and index is not None:
                failure.foreground_check = dict(stage=stage, index=index)
            raise failure

    def observe(self, launching=False, *, after_drift=False):
        # Paired reads are never retried on a transport error. A spare read
        # requires an acknowledged launch and one fully verified drift.
        self._dismiss_source = None
        launch_read = self._launched and (launching or after_drift)
        self._launched = False
        self._handoff = self.paired and launching and not after_drift and self._first_ack
        self._first_ack = False
        if not after_drift:
            self.device_pairs = []
        elif self.paired and (len(self.device_pairs) != 1 or self.device_pairs[0]['matched']):
            raise OutsideTarget()
        self._check_mode()
        if self.paired and self._paired_owner is None:
            if not self.route or not re.fullmatch(
                    r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+', self.package):
                raise OutsideTarget()
            self._paired_owner = (self.route, self.package)
        self.rolling_pairs = []
        pending = self.folder / 'pending.xml'
        # A resample consumes the same second attempt as a transport retry.
        for attempt in range(int(after_drift), 2):
            accepted = False
            drift = False
            try:
                # Check the budget before every paired or retry read, including
                # the first paired read after a slow launch.
                self._retrying = self.paired or (self.scoped and bool(attempt))
                self._resampling = self.scoped and after_drift
                result = self._observe(launching and not attempt, pending)
                if self._retrying:
                    self.retry_guard()
                if launch_read and dismiss_update(result[0]):
                    self._dismiss_source = result[0]
                accepted = True
                return result
            except OutsideTarget as exc:
                drift = exc.code == 'drift'
                self._launched = bool(launch_read and drift and self._handoff and not attempt)
                exc.retry_spent = bool(attempt)
                raise
            except (TimeoutError, ConnectionError, RemoteError) as error:
                if self.paired:
                    raise OutsideTarget() from None
                if attempt:
                    raise
                self.retry_guard()
                log = self.folder / 'observation-retries.json'
                retries = load(log) if log.exists() else []
                retries.append(dict(at=now(), error=type(error).__name__,
                                    message='' if self.scoped else str(error)[:180]))
                dump(log, retries)
                self.guard()
                time.sleep(OBSERVATION_RETRY_MS / 1000)
                self.retry_guard()
            finally:
                # An uncertain restore or late budget stop cannot contribute
                # a frame or an unconfirmed terminal drift to the receipt.
                if not accepted and self.paired:
                    confirmed = int(after_drift) + len(self.rolling_pairs) + int(drift)
                    del self.device_pairs[confirmed:]
                self._retrying = False
                self._resampling = False
                self._settling = False
        raise RuntimeError('页面采样失败')

    def _idle_timeout(self):
        settings = self.cmd('GET', SETTINGS)
        delay = settings.get('waitForIdleTimeout') if isinstance(settings, dict) else None
        require(type(delay) is int and 0 <= delay <= 2**31 - 1, '无法核对会话空闲等待')
        return delay

    def _set_idle_timeout(self, delay):
        self.cmd('POST', SETTINGS, {'settings': {'waitForIdleTimeout': delay}})
        require(self._idle_timeout() == delay, '会话空闲等待回读不符')

    def _observe(self, launching, pending):
        # Wait through the splash or transitions. Ignore changing geometry.
        time.sleep((LAUNCH_WAIT_MS if launching or self._settling else OBSERVATION_WAIT_MS) / 1000)
        # A transport ack is not permission to operate on an old window
        # when Android explicitly rejected or timed out the launch.
        if self.paired and launching and self._reply_kind in ('timeout', 'error'):
            raise OutsideTarget('launch_status')
        preflight = self.scoped and launching
        if not self._resampling and not self.paired:
            return self._capture_pair(pending, preflight=preflight)
        # Only a read-only paired observation or the spare launch observation.
        # UiAutomator2 waits for UI idle before clearing the source cache.
        # Never change device settings or leave the reduced timeout in use
        # for element location, gestures, verification or the next capture.
        original = self._idle_timeout()
        if original <= RESAMPLE_IDLE_MS:
            return self._capture_pair(pending, preflight=preflight)
        rejected = None
        try:
            self._set_idle_timeout(RESAMPLE_IDLE_MS)
            return self._capture_pair(pending, preflight=preflight)
        except OutsideTarget as exc:
            rejected = exc
            raise
        finally:
            # If stopped or over budget, the guard refuses further RPCs and
            # the worker tears down this session. Never proceed on uncertainty.
            try:
                self._set_idle_timeout(original)
            except Exception as recovery:
                if rejected is not None:
                    if self.paired:
                        # An uncertain restore rules out a spare read. Keep
                        # terminal rejections, including their original stage.
                        if rejected.code == 'drift':
                            raise OutsideTarget() from None
                        raise rejected from None
                    raise rejected from recovery
                raise

    def _device_pair(self, probe_index):
        self.retry_guard()
        if not self._paired_owner:
            raise OutsideTarget()
        request = os.urandom(16).hex()
        start = time.monotonic_ns()
        data = self.cmd('POST', '/execute/sync',
                        {'script': PAIR_SCRIPT, 'args': [{'request_id': request}]})
        elapsed = (time.monotonic_ns() - start) // 1_000_000
        self.retry_guard()
        self._check_mode()
        self.require_foreground('after_pair', probe_index)
        try:
            result = _decode_pair(data, self._paired_owner[1], request, elapsed)
        except OutsideTarget:
            raise
        except Exception:
            raise OutsideTarget() from None
        self.retry_guard()
        self._check_mode()
        return result

    def _capture_pair(self, pending, *, preflight=False):
        launch_probe = preflight or (self.paired and (self._resampling or self._settling))
        quick = False
        if self.paired and launch_probe:
            self._check_window('handoff' if self._handoff else 'precheck')
        last = None
        previous = None
        probes = []
        previous_ns = None
        remaining = MAX_XML_BYTES  # bounded in-memory XML characters, no extra device reads
        for i in range(6):
            if self.scoped:
                xml, view = self._scoped_source('barrier', probe_index=i + 1)
                front = self.package  # verified immediately after interpreting this XML
            else:
                xml = self.source()
                dump(pending, xml.encode())
                front = self.front()
                view = self.interpret(xml, self.package, front)
            # Only the first safe pre-read can shorten the initial probe
            # loop. The paired service still takes BOTH fresh trees itself.
            if self._handoff and i == 0 and any(not c['reason'] for c in view.choices):
                quick = True
                break
            # A repeated all-risk splash is not a useful stopping point.
            # Give it the remaining preflight reads, never interact with it.
            # A closing dialog, empty shell or partially drawn landing page
            # cannot terminate the post-dismiss probe loop prematurely.
            waiting = self._settling and not any(
                c['kind'] == 'tap' and not c['reason'] for c in view.choices)
            transient = launch_probe and i < 5 and (_all_risk(view) or waiting)
            if (not transient and last == (view.state, view.barrier)
                    and (view.choices or view.barrier or i >= 4)):
                break
            if self.scoped:
                slow = (previous_ns is not None and
                        self._source_received_ns - previous_ns >= ROLL_MIN_MS * 1_000_000)
                previous_ns = self._source_received_ns
                # Bound the inventory to one consecutive layout. A splash or
                # transition must not contaminate the later page's probes.
                comparable = (previous is not None and previous.page == view.page
                              and set(drift_categories(previous, view)) <= set(ROLL_FIELDS))
                if not comparable:
                    probes.clear()
                if not transient and comparable and previous.choices and view.choices:
                    if self._resampling:
                        break
                    # On a slow link, don't spend all six probes on changing
                    # labels once two independent probes and a live navigation
                    # candidate agree. This decides timing only.
                    if (preflight and (slow or self.paired) and len(probes) >= 2 and
                            any(not c['reason'] and c in previous.choices for c in view.choices)):
                        break
            previous = view
            last = (view.state, view.barrier)
            # Only a read followed by another pre-shot probe qualifies. Never
            # count either XML from the actual pair, even on the sixth read.
            if preflight and i < 5:
                remaining -= len(xml)
                if remaining >= 0:
                    probes.append(xml)
                else:
                    probes.clear()
            # Sleep between reads only. Do not let the last foreground check
            # go stale while waiting for a seventh stability probe that never runs.
            if not self.scoped or i < 5:
                delay = min(i+1, 4) if waiting else 1
                time.sleep(delay * STABILITY_WAIT_MS / 1000)
        if not self.scoped:
            encoded = self.cmd('GET', '/screenshot')
            png = base64.b64decode(encoded, validate=True)
            require(png.startswith(b'\x89PNG\r\n\x1a\n') and b'IEND' in png[-16:], '无效截图')
            return view, xml.encode(), png, front
        if quick:
            # Keep the minimum independently verified observation interval.
            time.sleep(STABILITY_WAIT_MS / 1000)
            self.require_foreground('before_pair', 1)
        start_ns = self._source_received_ns
        while True:
            if self.paired:
                # Each device window has its own pair of fresh source reads.
                # No probe or previous post-read can stand in for either one.
                prior = view
                xml, view, png, fresh, row = self._device_pair(i + 1)
                if launch_probe:
                    self._check_window('paired_return', i + 1)
                # A late modal can replace a safe probe. Require positive,
                # identical identification in both fresh device trees.
                modal = (launch_probe and not self._settling and view.state == fresh.state
                         and dismiss_update(view) and dismiss_update(view) == dismiss_update(fresh))
                if not modal and ((quick and not any(not c['reason'] for c in view.choices))
                                  or (launch_probe and i < 5 and _all_risk(view))):
                    raise OutsideTarget()
                if (prior.page != view.page or
                        not set(drift_categories(prior, view)) <= set(ROLL_FIELDS)):
                    probes.clear()
                    if self.rolling_pairs:
                        raise OutsideTarget()
                if self.rolling_pairs and _policies(prior) != _policies(view):
                    raise OutsideTarget()
                self.device_pairs.append(row)
                window_ms = row['host_ms']
            else:
                before_ns = self._source_received_ns
                encoded = self.cmd('GET', '/screenshot')
                # Never write an unpaired or out-of-scope observation, even as a temporary XML.
                next_xml, fresh = self._scoped_source('post_barrier')
                if not isinstance(encoded, (bytes, str)) or len(encoded) > MAX_IMAGE_B64:
                    raise OutsideTarget()
                try:
                    png = base64.b64decode(encoded, validate=True)
                except ValueError:
                    raise OutsideTarget() from None
                if not valid_screenshot(png):
                    raise OutsideTarget()
                window_ms = (self._source_received_ns - before_ns) // 1_000_000
            if fresh.state == view.state:
                return view, xml.encode(), png, front
            failure = OutsideTarget('drift', changes=drift_categories(view, fresh))
            failure.window_ms = window_ms
            same_layout = view.page == fresh.page and set(failure.changes) <= set(ROLL_FIELDS)
            if same_layout and len(probes) >= 2:
                from .screen import probe_inventory
                failure.inventory = probe_inventory(probes, self.package)
            # An earlier PNG is never paired with a later, non-adjacent XML.
            # Roll the verified post-read forward, discard the old pair,
            # recheck the foreground after decoding and take a new live PNG.
            if not (self._resampling and same_layout and view.choices
                    and failure.window_ms >= ROLL_MIN_MS
                    and len(self.rolling_pairs) < ROLL_LIMIT
                    and time.monotonic_ns() - start_ns < ROLL_BUDGET_MS * 1_000_000
                    and _policies(view) == _policies(fresh)):
                raise failure
            self.rolling_pairs.append(dict(ms=failure.window_ms, changes=list(failure.changes)))
            del png
            if not self.paired:
                del encoded
                xml = next_xml
            view = fresh
            self.require_foreground('after_pair', i + 1)
            if time.monotonic_ns() - start_ns >= ROLL_BUDGET_MS * 1_000_000:
                # The final scope query may itself consume the remaining time.
                self.rolling_pairs.pop()
                raise failure

    def operate(self, operation, current):
        # Consume this capability before any I/O, including failed lookups.
        source, self._dismiss_source = self._dismiss_source, None
        self._launched = False
        preparing = isinstance(operation, dict) and 'preparation' in operation
        if preparing:
            if (not self.paired or current is not source or operation != dismiss_update(current)):
                raise OutsideTarget('pre_action')
            self._check_window('precheck')
        if operation == 'launch':
            return self.start()
        if self.scoped:
            self.require_foreground()
        if operation == 'back':
            require(self.front() == self.package, '跨应用，禁止返回动作')
            return self.action('back', '/back', {})
        sel = operation['selector']
        attrs = {'package': self.package, **sel['attrs']}
        terms = ['@' + k + '=' + xpath_value(v) for k, v in attrs.items()]
        if 'child' in sel:
            q = xpath_value(sel['child'])
            terms.append(f'.//*[@text={q} or @content-desc={q}]')
        prop = 'clickable' if operation['kind'] == 'tap' else 'scrollable'
        terms += ["@enabled='true'", "not(@displayed='false')", "@"+prop+"='true'"]
        xp = "//*[" + " and ".join(terms) + "]"
        try:
            matches = self.cmd('POST', '/elements', {'using': 'xpath', 'value': xp})
            require(len(matches) == 1, '实时定位不唯一')
            element = matches[0][W3C]
            if self.scoped:
                # A driver reference must be usable as a single path component
                # and as a non-empty scroll target. No implicit default element.
                require(type(element) is str and element not in ('.', '..')
                        and re.fullmatch(r'[A-Za-z0-9_.:~-]{1,256}', element), '控件引用无效')
                _, fresh = self._scoped_source('barrier')
                self.require_foreground()
            else:
                fresh = self.interpret(self.source(), self.package, self.front())
            if preparing:
                self._check_window('precheck')
                self.require_foreground()
            allowed = operation == dismiss_update(fresh) if preparing else operation in fresh.choices
            require(fresh.state == current.state and not fresh.barrier and
                    allowed and not operation['reason'], '动作前页面或风险发生变化')
        except OutsideTarget:
            raise
        except Exception:
            # Nothing was dispatched. Do not route a lost selector, new risk or
            # unreadable precondition through post-action screenshot recovery.
            if self.scoped:
                raise OutsideTarget('pre_action') from None
            raise
        if operation['kind'] == 'tap':
            result = self.action('tap', '/element/' + quote(element, safe='') + '/click', {})
            self._settling = preparing
            return result
        return self.action('scroll', '/execute/sync', {'script': 'mobile: scrollGesture', 'args': [
            {'elementId': element, 'direction': 'down', 'percent': 0.8 if self.scoped else 0.72}]})
