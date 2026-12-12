"""In-memory evidence for one admitted observed-home session. No extra reads."""
from hashlib import sha256
import xml.etree.ElementTree as ET

from .ui_elements import fingerprint


def structure(nodes):
    # Flat inventory has no reliable password flag. Never serialize Android
    # values as labels, element IDs, selectors, classes or free-form flags.
    root = ET.Element('hierarchy', source='scoped-structure/1')
    for _, node in nodes:
        item = ET.SubElement(root, 'node')
        for flag in ('clickable', 'enabled', 'displayed', 'scrollable'):
            value = node[flag]
            if value in (True, 'true'):
                item.set(flag, 'true')
            elif value in (False, 'false'):
                item.set(flag, 'false')
    return ET.tostring(root, encoding='unicode')


class ObservedTrace:
    def __init__(self, session):
        self.events = []
        self.report = dict(schema='observed-home-trace/1', session=fingerprint(session),
                           pixels='window_ownership_unverified', events=self.events)
        self.last = None
        self.pending = None

    def snapshot(self, observer, page):
        xml = structure(observer.nodes)
        event = dict(seq=len(self.events)+1, kind='snapshot', page=page,
                     links=dict(observer.last_links), xml=xml,
                     sha256=sha256(xml.encode('utf-8')).hexdigest())
        self.events.append(event)
        self.last = event
        if self.pending is not None:
            self.pending['next_observation'] = event['seq']
            self.pending = None

    def acknowledged(self, operation, semantic, physical):
        event = dict(seq=len(self.events)+1, kind='acknowledged', operation=operation,
                     semantic_dispatch_id=semantic, dispatch_id=physical,
                     source_observation=self.last['seq'], next_observation=None,
                     cause='unverified')
        self.events.append(event)
        self.pending = event

    def unconfirmed(self, operation, semantic, delivery):
        write=delivery['downstream_write']
        self.events.append(dict(seq=len(self.events)+1, kind='not_sent' if write=='not_sent' else 'execution_unknown',
                                operation=operation, semantic_dispatch_id=semantic,
                                dispatch_id=delivery.get('dispatch_id'), downstream_write=write,
                                inner_acknowledged=delivery.get('inner_acknowledged') is True,
                                source_observation=self.last['seq'], next_observation=None,
                                cause='unverified'))


def delivery_label(event):
    if event.get('kind')=='not_sent' and event.get('downstream_write')=='not_sent':
        return '下游动作未发送'
    if event.get('downstream_write')=='complete':
        return '下游请求已写入，动作结果未知'
    return '下游派发待证，动作结果未知'


def action_error_lines(trace):
    from .driver_errors import ACTION_REASONS
    for item in trace.get('action_errors',[]):
        reason=item.get('reason')
        if item.get('operation')=='back' and reason in ACTION_REASONS|{'KeyboardInterrupt'}:
            yield '返回动作首错：'+reason
