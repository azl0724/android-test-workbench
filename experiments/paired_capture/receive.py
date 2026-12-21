"""Experimental T030 receiver. No endpoint, driver changes or automatic fallback."""
import base64
import json
import re
import secrets
from time import monotonic_ns
import xml.etree.ElementTree as ET

from workbench.blind.device import MAX_PNG_BYTES, OutsideTarget, valid_screenshot
from workbench.blind.screen import drift_categories, navigation_view


MAX_XML_BYTES = 4_000_000
MAX_INTERVAL_MS = 30_000
MAX_IMAGE_B64 = 4 * ((MAX_PNG_BYTES + 2) // 3)
MAX_REPLY = 12 * MAX_XML_BYTES + MAX_IMAGE_B64 + 1024
FIELDS = {'schema', 'before', 'after', 'image', 'interval_ms', 'request_id', 'bitmap_ms', 'encode_ms'}


def _closed_object(pairs):
    if len(pairs) != len(FIELDS) or {k for k, _ in pairs} != FIELDS:
        raise OutsideTarget()
    return dict(pairs)


def _view(xml, target, barrier):
    if (type(xml) is not str or not xml or len(xml) > MAX_XML_BYTES
            or len(xml.encode()) > MAX_XML_BYTES or '<!' in xml or '\x00' in xml):
        raise OutsideTarget()
    root = ET.fromstring(xml)
    if (root.tag != 'hierarchy' or not len(root) or root.get('package', target) != target or
            any((node is not root and node.get('package') != target)
                or (node.text or '').strip() or (node.tail or '').strip() for node in root.iter())):
        raise OutsideTarget('tree')
    view = navigation_view(xml, target, target)
    if view.barrier:
        raise OutsideTarget(barrier)
    if not view.page or not view.state:
        raise OutsideTarget()
    return view


def _decode(raw, target, request, elapsed_ns):
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_REPLY:
        raise OutsideTarget()
    data = json.loads(raw.decode(), object_pairs_hook=_closed_object)
    if (type(data) is not dict or type(data['schema']) is not int or data['schema'] != 1
            or data['request_id'] != request or type(data['interval_ms']) is not int
            or type(data['bitmap_ms']) is not int or type(data['encode_ms']) is not int
            or not 0 <= data['bitmap_ms'] <= data['interval_ms'] <= MAX_INTERVAL_MS
            or not 0 <= data['encode_ms'] <= 90_000
            or data['interval_ms'] + data['encode_ms'] > elapsed_ns // 1_000_000 + 2):
        raise OutsideTarget()
    before = _view(data['before'], target, 'barrier')
    after = _view(data['after'], target, 'post_barrier')
    encoded = data['image']
    if type(encoded) is not str or len(encoded) > MAX_IMAGE_B64:
        raise OutsideTarget()
    png = base64.b64decode(encoded, validate=True)
    if not valid_screenshot(png) or base64.b64encode(png).decode() != encoded:
        raise OutsideTarget()
    if before.state != after.state:
        raise OutsideTarget('drift', changes=drift_categories(before, after))
    # The original exploration engine still has to locate and fully revalidate
    # the control, then record and independently replay the path.
    metrics = dict(host_ms=elapsed_ns // 1_000_000, interval_ms=data['interval_ms'],
                   bitmap_ms=data['bitmap_ms'], encode_ms=data['encode_ms'])
    return (before, data['before'].encode(), png, target), metrics


def capture_once(phone, read_pair):
    """One in-memory response from an already owned, audited session.

    read_pair(request_id) is an injected adapter, not a network address or
    executable. It must enforce time and byte limits before buffering. The
    installed driver does not supply it. This experiment has no automatic mode.
    """
    if (not phone.scoped or phone.interpret is not navigation_view or not phone.route
            or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+', phone.package)):
        raise OutsideTarget()
    original = (phone.route, phone.package)
    phone.retry_guard()
    phone.require_foreground()
    phone.retry_guard()
    if original != (phone.route, phone.package):
        raise OutsideTarget()
    tag = secrets.token_hex(16)
    start = monotonic_ns()
    try:
        raw = read_pair(tag)
    except Exception:
        # Neither a timeout nor a lost response can trigger another capture.
        raise OutsideTarget() from None
    elapsed = monotonic_ns() - start
    phone.retry_guard()
    if original != (phone.route, phone.package):
        raise OutsideTarget()
    phone.require_foreground()
    try:
        result = _decode(raw, original[1], tag, elapsed)
    except OutsideTarget:
        raise
    except Exception:
        raise OutsideTarget() from None
    phone.retry_guard()
    if original != (phone.route, phone.package):
        raise OutsideTarget()
    return result
