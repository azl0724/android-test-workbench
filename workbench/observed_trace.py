"""In-memory evidence for one admitted observed-home session. No extra reads."""
from hashlib import sha256
import re
import xml.etree.ElementTree as ET

from .ui_elements import fingerprint
from .driver_errors import Halt


SCOPED = 'observed-home-trace/2'
ONCE_SCOPE = 'observed-home-once/1'
FIRST_SCOPE = 'first-package-observation/1'


def initial_inventory(observer):
    """One redacted projection; never a home verdict or a selection grant."""
    from .ui_elements import descriptors
    trace = observer.trace
    trace.check(observer)
    if observer.anchors or observer.navigation or trace.events or observer.configured:
        raise Halt('driver_initial_scope')
    snapshot=observer.snapshot()
    trace.check(observer)
    event,=trace.events
    if snapshot['page']!=event['page'] or event['links']!=dict(
            before='http-4',inventory='http-5',after='http-6'):
        raise Halt('driver_initial_scope')
    controls=[]
    for index, ((_,node), desc) in enumerate(zip(observer.nodes,descriptors(observer.nodes),strict=True),1):
        flags={}
        for key in ('enabled','clickable','scrollable','checkable'):
            value=node[key]
            flags[key]=True if value in (True,'true') else False if value in (False,'false') else None
        controls.append(dict(index=index,item=desc['item'],selectors=desc['selectors'],**flags))
    if fingerprint([node for _,node in observer.nodes])!=event['page']:
        raise Halt('driver_initial_scope')
    return dict(schema=FIRST_SCOPE,event=event,controls=controls,
                digest=fingerprint([FIRST_SCOPE,event,controls]))


def initial_result(data):
    """Shared live/offline classification. Preserve observations on teardown failure."""
    env=data.get('environment',{})
    if env.get('operation_scope')!=FIRST_SCOPE and 'initial_observation' not in data:
        return None
    try:
        row=data['initial_observation']
        event,controls=row['event'],row['controls']
        session=env['session']
        if not (data['mode']=='run' and env['operation_scope']==row['schema']==FIRST_SCOPE
                and env['start_mode']=='initial_observation'
                and env['source_kind']=='flat-package-element-projection'
                and env['package']==event['package']==data['package']=='com.pengyou.cloneapp'
                and re.fullmatch('[0-9a-f]{64}',session) and event['session']==session
                and event['kind']=='snapshot' and type(event['seq']) is int and event['seq']==1
                and re.fullmatch('[0-9a-f]{64}',event['page'])
                and 'home_verified' not in event and valid_structure(event)
                and event['links']==dict(before='http-4',inventory='http-5',after='http-6')
                and type(controls) is list and 0<len(controls)<=100
                and len(controls)==event['xml'].count('<node ')
                and all(type(c['index']) is int and c['index']==i for i,c in enumerate(controls,1))
                and row['digest']==fingerprint([FIRST_SCOPE,event,controls])
                and data['exploration']['pages']==[dict(id=event['page'],title='首次观察（非首页判定）',path=[])]
                and not data['exploration']['coverage'] and not data['validation']['coverage']
                and not data.get('observed_trace') and not data.get('navigation_dispatches')):
            return 'unverified'
        cleanup=data.get('cleanup_status') or {}
        if cleanup.get('session') not in (None,session):
            return 'unverified'
        if (cleanup.get('session')==session and cleanup.get('quarantined') is False
                and all(cleanup.get(k) is True for k in ('clean','delete_confirmed',
                                                         'server_stopped','helper_terminal_verified'))
                and cleanup.get('watchdog_expired') is False and not data.get('issues')
                and not data.get('errors') and not data.get('cleanup_errors')):
            return 'complete'
        return 'observed_only'
    except (KeyError,TypeError,AttributeError,ValueError):
        return 'unverified'


def initial_label(result):
    return {'complete':'目标包投影已记录，同会话清退已确认',
            'observed_only':'已保留投影，执行或清退未确认',
            'unverified':'未取得可关联的目标包投影'}[result] + '。未判定首页，未导航或返回；非完整层级，未截图。'
_NODE = r'<node(?: (?:clickable|enabled|displayed|scrollable)="(?:true|false)"){0,4} />'
_STRUCTURE = re.compile(r'<hierarchy source="scoped-structure/1">(?:'+_NODE+r'){1,500}</hierarchy>')


def valid_structure(event):
    xml = event.get('xml')
    return (isinstance(xml, str) and len(xml) <= 65536 and _STRUCTURE.fullmatch(xml)
            and sha256(xml.encode()).hexdigest() == event.get('sha256'))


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
    def __init__(self, session, *, observer=None):
        self.events = []
        self.report = dict(schema='observed-home-trace/1', session=fingerprint(session),
                           pixels='window_ownership_unverified', events=self.events)
        self.last = None
        self.pending = None
        self.scope = {}
        if observer is not None:
            self.scope = dict(session=fingerprint(session), package=observer.package)
            self.report.update(schema=SCOPED, **self.scope)
            self.transport = observer.http
            self.check(observer)

    def check(self, observer):
        if self.scope and (observer.http is not self.transport or observer.package!=self.scope['package']
                           or not observer.session.startswith('/session/')
                           or fingerprint(observer.session.removeprefix('/session/'))!=self.scope['session']):
            raise Halt('driver_observed_scope_changed')

    def snapshot(self, observer, page):
        self.check(observer)
        xml = structure(observer.nodes)
        event = dict(seq=len(self.events)+1, kind='snapshot', page=page,
                     links=dict(observer.last_links), xml=xml,
                     sha256=sha256(xml.encode('utf-8')).hexdigest(), **self.scope)
        self.events.append(event)
        self.last = event
        if self.pending is not None:
            self.pending['next_observation'] = event['seq']
            self.pending = None

    def acknowledged(self, operation, semantic, physical):
        event = dict(seq=len(self.events)+1, kind='acknowledged', operation=operation,
                     semantic_dispatch_id=semantic, dispatch_id=physical,
                     source_observation=self.last['seq'], next_observation=None,
                     cause='unverified', **self.scope)
        self.events.append(event)
        self.pending = event

    def unconfirmed(self, operation, semantic, delivery):
        write=delivery['downstream_write']
        self.events.append(dict(seq=len(self.events)+1, kind='not_sent' if write=='not_sent' else 'execution_unknown',
                                operation=operation, semantic_dispatch_id=semantic,
                                dispatch_id=delivery.get('dispatch_id'), downstream_write=write,
                                inner_acknowledged=delivery.get('inner_acknowledged') is True,
                                source_observation=self.last['seq'], next_observation=None,
                                cause='unverified', **self.scope))


def _http(value):
    if isinstance(value,str) and re.fullmatch('http-[1-9][0-9]{0,9}',value):
        return int(value[5:])
    return 0


def _consistent(data, trace):
    session, package = trace.get('session'), trace.get('package')
    env = data.get('environment',{})
    if not (isinstance(session,str) and re.fullmatch('[a-f0-9]{64}',session)
            and session==env.get('session')==data.get('cleanup_status',{}).get('session',session)
            and package and package==data.get('package')==env.get('package')):
        return False
    last = semantic = 0
    operations = []
    # The trace pins session and package. Within it a full page fingerprint
    # has one deterministic projection, but the converse is not true.
    structures = {}
    for seq,event in enumerate(trace['events'],1):
        if (type(event.get('seq')) is not int or event['seq']!=seq
                or event.get('session')!=session or event.get('package')!=package):
            return False
        if event['kind']=='snapshot':
            links = event['links']
            before, inventory, after = (_http(links.get(k)) for k in ('before','inventory','after'))
            if 'shared_focus' in links:
                # Only the two adjacent pre-click reads can share an endpoint.
                if not (seq==3 and not operations and env.get('operation_scope')==ONCE_SCOPE
                        and env.get('start_mode')=='observed_home'
                        and links['shared_focus']=='selection' and before==last
                        and trace['events'][0].get('home_verified') is True
                        and trace['events'][0]['page']==trace['events'][1]['page']
                        and _http(trace['events'][1]['links']['inventory'])+1==before
                        and before+1==inventory and inventory+1==after):
                    return False
            elif before<=last:
                return False
            if not (before < inventory < after and valid_structure(event)
                    and re.fullmatch('[a-f0-9]{64}',event['page'])):
                return False
            if structures.setdefault(event['page'], event['sha256']) != event['sha256']:
                return False
            last = after
        else:
            operations.append(event.get('operation'))
            key = event.get('semantic_dispatch_id')
            if (operations not in (['tap'],['tap','back'])
                    or event['kind'] not in ('acknowledged','execution_unknown','not_sent')
                    or not isinstance(key,str) or not re.fullmatch('semantic-[1-9][0-9]{0,9}',key)
                    or int(key[9:])<=semantic or type(event.get('source_observation')) is not int
                    or seq<2 or trace['events'][seq-2]['kind']!='snapshot'
                    or event.get('source_observation')!=seq-1):
                return False
            semantic = int(key[9:])
            if event['kind']!='acknowledged':
                if seq!=len(trace['events']):
                    return False
                continue
            if not last < _http(event.get('dispatch_id')):
                return False
            last = _http(event['dispatch_id'])
    return True


def page_evidence(data):
    """Index existing events, never infer a transition from an acknowledgement."""
    trace = data.get('observed_trace') or {}
    if trace.get('schema')!=SCOPED:
        return None
    try:
        return _index(data,trace) if _consistent(data,trace) else dict(status='inconsistent_evidence')
    except (KeyError,TypeError,AttributeError,IndexError):
        # A partial record must not prevent publication of the original facts.
        return dict(status='inconsistent_evidence')


def verified_home(event):
    value = event.get('home_verified')
    return value if type(value) is bool else None


def _bound_page(pages, key, path, event):
    records = [p for p in pages if p.get('id') == key]
    return (len(records)==1 and key and key==event.get('exploration_page')
            and records[0].get('path')==path
            and type(records[0].get('observation')) is int
            and records[0]['observation']==event['seq']
            and records[0].get('fingerprint')==event['page'])


def _bound_tap(row, action):
    path = row.get('path')
    if not isinstance(path,list) or len(path)!=1 or set(path[0])!={'tap'}:
        return False
    selector = path[0]['tap']
    if not isinstance(selector,dict) or len(selector)!=1:
        return False
    key,value = next(iter(selector.items()))
    field = {'id':'resource-id','desc':'content-desc','text':'text'}.get(key)
    return (field and isinstance(value,str) and value
            and fingerprint((field,value))==action.get('selector_sha256')
            ==row['action_receipt'].get('selector_sha256'))


def _index(data,trace):
    events = trace['events']
    result = dict(status='indexed', session=trace['session'], package=trace['package'],
                  first_launch_prompts='not_tested', cause='unverified')
    def page(event=None):
        if event is None:
            return dict(status='not_observed', screenshot='not_observed')
        return dict(status='observed', observation=event['seq'], page=event['page'],
                    xml_sha256=event['sha256'], screenshot='scoped_screenshot_unavailable')
    first = events[0] if events and events[0]['kind']=='snapshot' else None
    result['first_screen'] = dict(page(first), home_verified=first and verified_home(first))
    pages = data.get('exploration',{}).get('pages',[])
    rows = data.get('exploration',{}).get('coverage',[])
    navigation = None
    row = None
    for op,stage in (('tap','first_navigation'),('back','back')):
        item = result[stage] = dict(page(), action='not_observed', outcome='unverified')
        actions = [e for e in events if e.get('operation')==op]
        if len(actions)!=1:
            continue
        action, = actions
        n = action['seq']
        item.update(action=action['kind'], action_event=n, semantic_dispatch_id=action['semantic_dispatch_id'],
                    dispatch_id=action.get('dispatch_id') if _http(action.get('dispatch_id')) else None)
        item['source']=action['source_observation']
        if not (action['kind']=='acknowledged' and n<len(events)
                and type(action.get('next_observation')) is int and action['next_observation']==n+1
                and events[n]['kind']=='snapshot'):
            continue
        source,dest = events[n-2],events[n]
        def matches(receipt):
            return (isinstance(receipt,dict) and receipt.get('schema')==f'android-{op}-action/1'
                    and all(receipt.get(k)==action[k] for k in
                            ('session','package','semantic_dispatch_id','dispatch_id')))
        if op=='tap':
            item['immediate_observation']=dest['seq']
            matches_rows = [r for r in rows if matches(r.get('action_receipt'))]
            if len(matches_rows)!=1 or n+1>=len(events):
                continue
            row = matches_rows[0]
            target = events[n+1]
            if not (first and row.get('status')=='explored' and _bound_tap(row,action)
                    and target['kind']=='snapshot' and row.get('page')!=row.get('target')
                    and _bound_page(pages,row.get('page'),[],first)
                    and _bound_page(pages,row.get('target'),row['path'],target)):
                continue
            item['exploration_observation']=target['seq']
            # Only collapse the two readings when their full identities agree.
            # Sanitized XML deliberately omits optional attributes.
            same = dest['page']==target['page']
            item.update(page(dest if same else target))
            if (same and verified_home(first) is True
                    and first['page']==source['page']!=target['page']):
                item['outcome']='different_page_observed'
                navigation = target
        else:
            item.update(page(dest))
            if not (navigation and navigation['seq']<source['seq'] and navigation['page']==source['page']):
                continue
            seen = row.get('return_observation',{})
            if (matches(seen.get('receipt')) and seen.get('observation')==dest['links']
                    and seen.get('home_observed') is True and dest.get('home_verified') is True
                    and dest['page']==first['page']):
                item['outcome']='home_observed'
    return result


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
