"""Explicit read-only legacy entry, independent of the S1 coverage reducer."""
import json
import hashlib
import os
from pathlib import Path
import stat
import sys
from types import SimpleNamespace
import xml.etree.ElementTree as ET
from urllib.parse import quote

from .observed_trace import ONCE_SCOPE
from .driver_session import (ONCE_OPERATIONS, ONCE_REQUESTS, ONCE_SECONDS,
                             FIRST_SCOPE, FIRST_OPERATIONS, FIRST_REQUESTS,
                             once_intent, owned_session, require, session_inputs)
from .ui_android import AndroidExplorerTransport
from .ui_observation import ScopedObserver
from .ui_elements import descriptors, fingerprint
from .ui_scroll import ScopedScroller
from .driver_errors import Halt
from .helper_admission import PACKAGES


def read_json(path, private=False):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_size <= 65536, 'driver_input_file')
        if private:
            require(info.st_uid == os.getuid() and not info.st_mode & 0o077 and info.st_nlink == 1,
                    'driver_profile_not_private')
        def unique(pairs):
            value = {}
            for key, entry in pairs:
                require(key not in value, 'driver_duplicate_key')
                value[key] = entry
            return value
        raw = stream.read(65537)
        require(len(raw) <= 65536, 'driver_input_size')
        return json.loads(raw, object_pairs_hook=unique)


def load_scope(package, profile_path, task_path):
    task, profile = read_json(task_path), read_json(profile_path, private=True)
    require(isinstance(task, dict) and set(task) <= {
        'schema','strategy','package','data_scope','permissions','agreements',
        'driver_profile_ref','authorization_ref','start','limits','operation_scope'}, 'driver_task_fields')
    require(task.get('schema') == 'android-ui-task/1' and task.get('strategy') == 'legacy'
            and task.get('package') == package and task.get('data_scope','read_only') == 'read_only'
            and not task.get('permissions') and not task.get('agreements'), 'driver_task_scope')
    fields = {'schema','profile_id','authorization_ref','serial','package','activity','system_port',
              'runtime','navigation','home_anchor','data_scope','allowed_operations','helper_packages'}
    require(isinstance(profile,dict) and set(profile)-{'scroll_grants','operation_scope'} == fields, 'driver_profile_fields')
    require(profile['schema'] == 'android-ui-device/1' and profile['package'] == package
            and profile['data_scope'] == 'read_only', 'driver_profile_scope')
    for field, reference in [('profile_id','driver_profile_ref'),('authorization_ref','authorization_ref')]:
        require(isinstance(profile[field],str) and 0 < len(profile[field]) <= 160
                and profile[field] == task.get(reference), 'driver_authorization_binding')
    once = 'operation_scope' in profile or 'operation_scope' in task
    initial = profile.get('operation_scope') == FIRST_SCOPE
    operations = list(FIRST_OPERATIONS if initial else ONCE_OPERATIONS)
    if once:
        require(profile.get('operation_scope') == task.get('operation_scope') == (FIRST_SCOPE if initial else ONCE_SCOPE)
                and task.get('data_scope') == 'read_only' and 'scroll_grants' not in profile
                and task.get('permissions',[]) == [] and task.get('agreements',[]) == []
                and profile['authorization_ref'].strip() and profile['profile_id'].strip()
                and type(task.get('limits')) is dict
                and task['limits'] == dict(max_seconds=ONCE_SECONDS, max_actions=FIRST_REQUESTS if initial else ONCE_REQUESTS)
                and type(task['limits']['max_seconds']) is int, 'driver_once_scope')
    else:
        operations.append('restart')
    if 'scroll_grants' in profile:
        grants = profile['scroll_grants']
        require(isinstance(grants,list) and 1 <= len(grants) <= 8, 'driver_scroll_grants')
        seen=set()
        for grant in grants:
            try: ScopedScroller(SimpleNamespace(package=package),grant)
            except Halt as error: raise ValueError('driver_scroll_grant') from error
            require(grant['authorization_ref']==profile['authorization_ref'],'driver_scroll_authorization')
            key=(tuple(grant['page_anchor']),tuple(grant['container']))
            require(key not in seen,'driver_scroll_duplicate');seen.add(key)
        operations.append('scroll')
    require(profile['allowed_operations'] == operations
            and profile['helper_packages'] == list(PACKAGES),
            'driver_lifecycle_scope')
    def selector(value):
        return (isinstance(value,list) and len(value)==2 and value[0] in {'resource-id','content-desc','text'}
                and isinstance(value[1],str) and 0 < len(value[1]) <= 200)
    if initial:
        from .local_operator import first_grant
        require(package=='com.pengyou.cloneapp' and first_grant(profile['authorization_ref'])
                and profile['home_anchor']==[] and profile['navigation']==[]
                and task.get('start')=={'mode':'initial_observation'},'driver_initial_scope')
        profile['_initial_only']=True
    require(initial or selector(profile['home_anchor']) and isinstance(profile['navigation'],list)
            and len(profile['navigation']) <= 100 and all(selector(v) for v in profile['navigation']),
            'driver_selectors')
    start={'mode':'initial_observation'} if initial else {'anchor':{'id':profile['home_anchor'][1]}}
    if not initial and task.get('start') == dict(start,mode='observed_home'):
        require(package=='com.pengyou.cloneapp' and 'scroll_grants' not in profile,'driver_home_binding')
        profile['_observed_home']=True
    else:
        require(task.get('start') == start, 'driver_home_binding')
    if once and not initial:
        require(profile.get('_observed_home') is True and len(profile['navigation']) == 1
                and profile['navigation'][0] != profile['home_anchor'], 'driver_once_home')
    limits = task.get('limits', {})
    require(isinstance(limits,dict) and set(limits) <= {'max_seconds','max_actions'}, 'driver_limits')
    profile, limits, _ = session_inputs(profile, {'max_seconds':limits.get('max_seconds',900),
                                                  'max_actions':limits.get('max_actions',10000)})
    profile['_task_digest']=hashlib.sha256(json.dumps(task,sort_keys=True,separators=(',',':'),
                                                     allow_nan=False).encode('ascii')).hexdigest()
    return profile, limits


class TransportLedger:
    """Private durable wire facts, never a page/coverage/success report."""
    def __init__(self, root):
        self.root, self.seq = root, 0
        self._issued=0
        self.finalized = False
        fd = os.open(root/'journal.jsonl', os.O_RDWR|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW, 0o600)
        self.stream = os.fdopen(fd,'w+')

    def append(self, kind, **data):
        if kind=='health' and data.get('status')=='finished':
            data['requires_commit']=self.decision
        start=self.stream.tell()
        ordinal=self._issued+1
        row=json.dumps(dict(event_seq=ordinal,kind=kind,data=data),sort_keys=True,allow_nan=False)+'\n'
        # Reserve before the first possible write. Even an interrupted or
        # unconfirmed row may be visible; finalization must not reuse its ID.
        self._issued=ordinal
        self.stream.write(row)
        self.stream.flush()
        try:
            os.fsync(self.stream.fileno())
            if self.seq==ordinal-1:self.seq=ordinal
        except BaseException as first:
            if isinstance(first,KeyboardInterrupt) and (
                    kind=='intent' and data.get('layer')=='semantic' or
                    kind=='terminal' and data.get('status')=='completed'):
                # The signal can land after fsync but before the cursor
                # advances. Seal these same flushed bytes, not a new row.
                try:
                    os.fsync(self.stream.fileno())
                    # A later fsync does not adjudicate an earlier missing
                    # acknowledgement. seq denotes the confirmed prefix.
                    if self.seq==ordinal-1:self.seq=ordinal
                except (Exception,KeyboardInterrupt) as secondary:
                    first.driver_cleanup_errors=[dict(phase='journal_resync',
                        type=type(secondary).__name__,reason='journal_resync_failed')]
            if kind=='health':
                try:
                    self.stream.seek(start)
                    self.stream.truncate()
                    os.fsync(self.stream.fileno())
                except Exception as rollback:
                    first.add_note('health_truncate_failed: '+type(rollback).__name__)
            raise

    def close(self):
        self.stream.close()

    def navigation_cursor(self):
        return self.stream.tell(), self.seq

    def confirmed_navigation(self,cursor,semantic,session,op,physical,element_hash):
        """One bounded interval of this already-open journal, no new device read."""
        if not physical:return False
        offset,seq=cursor
        fd=self.stream.fileno()
        size=os.fstat(fd).st_size-offset
        if not 0<size<=262144:return False
        data=os.pread(fd,size,offset)
        if len(data)!=size or not data.endswith(b'\n'):return False
        rows=[json.loads(line) for line in data.splitlines()]
        if [r['event_seq'] for r in rows]!=list(range(seq+1,self.seq+1)):return False
        intents=[r['data'] for r in rows if r['kind']=='intent']
        sem=[v for v in intents if v.get('layer')=='semantic']
        if not sem or rows[0]['kind']!='intent' or rows[0]['data'] is not sem[0]:return False
        if len(sem)!=1 or not all(sem[0].get(k)==v for k,v in
                [('dispatch_id',semantic),('session',session),('operation',op)]):return False
        actions=[v for v in intents if v.get('command',{}).get('kind') in ('back','tap')]
        command=dict(kind=op,session=session)
        if op=='tap':command['element_hash']=element_hash
        if len(actions)!=1 or actions[0].get('dispatch_id')!=physical or actions[0]['command']!=command:return False
        matches=[r for r in rows if r['data'].get('dispatch_id')==physical]
        if [r['kind'] for r in matches]!=['intent','terminal']:return False
        final=matches[1]['data']
        return (final.get('status')=='completed' and final.get('http_status')==200
                and final.get('transport_sent') is True and final.get('evidence',{}).get('acknowledged') is True)

    def finalize(self):
        if self.finalized:
            return []
        self.finalized=True
        failures=[]
        for phase, action in (('journal_finish',lambda:self.append('finish',complete=False)),
                              ('journal_close',self.close)):
            try:action()
            except BaseException as error:failures.append((phase,error))
        return failures


class ScopedLegacyDevice:
    observed_home = False
    initial_only = False
    _once_input = None

    def __init__(self, package, profile_path, task_path, directory):
        self.profile, self.limits = load_scope(package,profile_path,task_path)
        self._once_input = (fingerprint([self.profile,self.limits])
                            if 'operation_scope' in self.profile else None)
        self.package, self.directory = package, Path(directory)
        self.metadata = dict(package=package,version='unknown',driver='pinned-owned-appium',
                             source_kind='flat-package-element-projection',process_exit_evidence='unavailable')
        self.observed_home = self.profile.get('_observed_home') is True
        self.initial_only = self.profile.get('_initial_only') is True
        if self.initial_only:
            self.metadata.update(start_mode='initial_observation',operation_scope=FIRST_SCOPE)
        if self.observed_home:
            self.metadata['start_mode']='observed_home'
            if self._once_input is not None:
                self.metadata['operation_scope']=ONCE_SCOPE

    def _check_once(self):
        if self._once_input is None:
            require('operation_scope' not in getattr(self,'profile',{}), 'driver_once_changed')
            return
        original = {k:v for k,v in self.profile.items() if k != '_invocation'}
        require(self.initial_only is (self.profile.get('_initial_only') is True)
                and self.observed_home is (not self.initial_only) and self.package == self.profile['package']
                and fingerprint([original,self.limits]) == self._once_input,
                'driver_once_changed')
        once_intent(self.profile,self.limits)

    def validate_start(self,args,rules):
        if self._once_input is not None:
            require(args.command=='run' and args.repeats==1 and not rules and args.rules is None
                    and args.html_report and (args.max_pages,args.max_depth,args.max_actions)==(
                        (1,0,0) if self.initial_only else (2,1,1)),
                    'driver_once_run_scope')
        if not self.observed_home:return
        # One snapshot-based check or one discovery round trip. No replay
        # from an invented restart; keep the reserved cleanup stream intact.
        require(args.repeats==1 and len(rules)<=1 and
                (args.command=='run' or (args.command=='retest' and len(rules)==1)) and
                all(len(r['steps'])==1 and set(r['steps'][0])=={'expect'} for r in rules),
                'driver_observed_rule_scope')
        if args.command=='run':
            require(args.max_actions==0 or (not rules and args.max_actions==1
                    and args.max_depth>=1 and args.max_pages>=2),'driver_observed_action_scope')

    def observe_home(self):
        xml=self.source()
        field,value=self.profile['home_anchor']
        matched=sum(n[field]==value for _,n in self.observer.nodes)==1
        self.observer.trace.last['home_verified']=matched
        require(matched,'driver_home_mismatch')
        self._home=fingerprint([n for _,n in self.observer.nodes])
        # A selector describes what was shown. Only the W3C reference on
        # this observer's session identifies the object selected for a click.
        self._home_targets={}
        for field,value in self.observer.navigation:
            refs=[ref for ref,node in self.observer.nodes if node[field]==value]
            if len(refs)==1:
                self._home_targets[field,value]=(self.observer.session,refs[0])
        return xml

    def observed_entry(self,step):
        if set(step)!={'tap'}:return False
        fields={'id':'resource-id','desc':'content-desc','text':'text'}
        key,value=next(iter(step['tap'].items()))
        return [fields[key],value] in self.profile['navigation']

    def observed_return(self):
        receipt=self.rule_back()
        page=fingerprint([n for _,n in self.observer.nodes])
        self.observer.trace.last['home_verified']=page==self._home
        return dict(receipt=receipt,home_observed=page==self._home,
                    observation=dict(self.observer.last_links),cause='unverified')

    def validate_rules(self, rules):
        if self._once_input is not None:
            require(not rules, 'driver_once_run_scope')
        # Keep writes, diagnostics and foreign scope outside this entry.
        for rule in rules:
            for step in rule['steps']:
                require(set(step) <= {'tap','expect','expect_absent','require','back','restart','scroll'}, 'driver_rule_scope')
                if 'scroll' in step:
                    require(any(step['scroll'] in g['directions'] for g in self.profile.get('scroll_grants',[])),
                            'driver_scroll_unverified')
                if 'tap' in step:
                    fields = {'id':'resource-id','desc':'content-desc','text':'text'}
                    selector = step['tap']; key,value = next(iter(selector.items()))
                    require([fields.get(key),value] in self.profile['navigation'], 'driver_rule_navigation_scope')

    def __enter__(self):
        self._check_once()
        self.directory.mkdir(parents=True,mode=0o700,exist_ok=False)
        self.journal = TransportLedger(self.directory)
        self.journal.append('start',package=self.package,evidence_kind='transport_only')
        entered = False
        try:
            from .device_lease import DeviceLease
            try:prior=DeviceLease(self.profile['serial']).inspect_prior_state()
            except OSError as exc:
                raise ValueError('driver_prior_lease_unreadable') from exc
            self.journal.append('prior_lease',evidence_kind='host_observation_only',status=prior)
            self.context = owned_session(self.profile,self.limits,self.directory,self.journal)
            self.http, session, self.state = self.context.__enter__(); entered = True
            self.session = '/session/'+quote(session,safe='')
            self.observer = ScopedObserver(self.http,session,self.package,
                navigation=[tuple(s) for s in self.profile['navigation']],
                anchors=[] if self.initial_only else [tuple(self.profile['home_anchor'])])
            if self.observed_home or self.initial_only:
                from .observed_trace import ObservedTrace
                self.observer.trace=ObservedTrace(self.session.split('/')[2], observer=self.observer)
                self.metadata['session']=fingerprint(self.session.split('/')[2])
            if not self.initial_only:
                self.adapter = AndroidExplorerTransport(self.http,self.observer,self.journal,
                                                        once=self._once_input is not None)
            return self
        except BaseException as first:
            try:
                if entered: self.context.__exit__(*sys.exc_info())
            finally:
                if not self.journal.finalized:
                    try:self.journal.close()
                    except BaseException as error:
                        first.driver_cleanup_errors=getattr(first,'driver_cleanup_errors',[])+[
                            dict(phase='journal_close',type=type(error).__name__,reason='journal_close_failed')]
            raise

    def __exit__(self,*exc):
        first=exc[1]
        try:
            result = self.context.__exit__(*exc)
            # contextmanager returns False (rather than raising) when the inner
            # generator rethrows the identical work exception. Preserve that
            # exception, including the cleanup details attached by owned_session.
            if exc[1] is not None:
                return False
            require(self.state['clean'],'driver_cleanup_unverified')
            return result
        except BaseException as error:
            first=error
            raise
        finally:
            failures=self.journal.finalize()
            if failures:
                primary=first if first is not None else failures[0][1]
                prior=getattr(primary,'driver_cleanup_errors',[])
                primary.driver_cleanup_errors=prior+[
                    dict(phase=phase,type=type(err).__name__,reason=phase+'_failed')
                    for phase,err in failures]
                if first is None:raise primary

    def restart(self):
        require(not self.observed_home and self._once_input is None,'driver_observed_restart_forbidden')
        reply = self.http.request('POST',self.session+'/appium/device/terminate_app',
                                  {'appId':self.package},category='recovery')
        require(isinstance(reply,dict) and type(reply.get('value')) is bool,'driver_terminate_ack')
        snapshot = self.adapter.request('restart',category='recovery')
        require(self.profile['home_anchor'][1] in snapshot['anchors'],'driver_home_mismatch')

    def foreground(self):
        return self.observer.request('GET','/appium/device/current_package')

    def source(self):
        self._assertion_snapshot=None
        snapshot=self.observer.snapshot()
        root = ET.Element('hierarchy',source='flat-package-element-projection')
        for _, node in self.observer.nodes:
            # A null accessibility attribute is absent, not a literal
            # "None" selector, title or entry label.
            ET.SubElement(root,'node',{k:str(v).lower() if isinstance(v,bool) else str(v)
                                       for k,v in node.items() if v is not None})
        xml=ET.tostring(root,encoding='unicode')
        self._assertion_snapshot=(snapshot,dict(self.observer.last_links),list(self.observer.nodes))
        return xml

    def assertion_receipt(self,operation,selector):
        cached=getattr(self,'_assertion_snapshot',None)
        self._assertion_snapshot=None
        fields={'id':'resource-id','desc':'content-desc','text':'text'}
        require(cached is not None and operation in {'require','expect','expect_absent'} and
                isinstance(selector,dict) and len(selector)==1 and next(iter(selector)) in fields,
                'assertion_observation_missing')
        key,value=next(iter(selector.items()));field=fields[key]
        snapshot,links,nodes=cached
        count=sum(node.get(field)==value for _,node in nodes)
        require(bool(value) and (count==0 if operation=='expect_absent' else count>0),
                'assertion_observation_mismatch')
        require(snapshot.get('allowed') is True and all(isinstance(v,str) and v for v in links.values())
                and set(links)=={'before','inventory','after'},'assertion_links_missing')
        return dict(schema='android-business-assertion/1',operation=operation,
                    selector_sha256=fingerprint((field,value)),match_count=count,package=self.package,
                    session=fingerprint(self.session.split('/')[2]),
                    observation={k:snapshot[k] for k in ('allowed','page','viewport')},links=links)

    def tap(self, selector):
        self._check_once()
        fields = {'id':'resource-id','desc':'content-desc','text':'text'}
        require(isinstance(selector,dict) and len(selector)==1 and next(iter(selector)) in fields,'driver_selector')
        key,value = next(iter(selector.items())); field = fields[key]
        require([field,value] in self.profile['navigation'],'driver_navigation_scope')
        snapshot = self.observer.snapshot()
        if self.observed_home and getattr(self,'_home',None)!=snapshot['page']:
            raise Halt('driver_observed_source_changed')
        matches = [d for (_,n),d in zip(self.observer.nodes,descriptors(self.observer.nodes)) if n[field]==value]
        require(len(matches)==1,'driver_selector_ambiguous')
        edge = matches[0]
        selected=None
        if self.observed_home:
            selected=getattr(self,'_home_targets',{}).get((field,value))
            require(selected is not None and selected[0]==self.observer.session
                    and fingerprint(selected[1])==edge['element_hash'],'driver_observed_element_changed')
        self.adapter.request('tap',edge=edge['id'],item=edge['item'],category='user_action',
                             semantic_context=[snapshot['page'],snapshot['viewport']],
                             **({'selected_target':selected, 'selector_digest':fingerprint((field,value))}
                                if selected is not None else {}))
        semantic=self.adapter.last_completed_dispatch
        physical=self.adapter.last_completed_command
        require(isinstance(semantic,str) and semantic and isinstance(physical,str) and physical,
                'tap_action_receipt_missing')
        return dict(schema='android-tap-action/1',package=self.package,
                    session=fingerprint(self.session.split('/')[2]),selector_sha256=fingerprint((field,value)),
                    semantic_dispatch_id=semantic,dispatch_id=physical)

    def back(self):
        require(not self.initial_only,'driver_initial_read_only')
        self._check_once()
        self.adapter.request('back',category='recovery')

    def rule_back(self):
        """An explicit user step, unlike exploration/backtracking recovery."""
        require(not self.initial_only,'driver_initial_read_only')
        self._check_once()
        self.adapter.request('back',category='user_action')
        semantic = self.adapter.last_completed_dispatch
        physical = self.adapter.last_completed_command
        require(isinstance(semantic,str) and semantic and isinstance(physical,str) and physical,
                'back_action_receipt_missing')
        return dict(schema='android-back-action/1',package=self.package,
                    session=fingerprint(self.session.split('/')[2]),
                    semantic_dispatch_id=semantic,dispatch_id=physical)

    def screenshot(self):
        raise ValueError('scoped_screenshot_unavailable')

    def input(self,*args):
        raise ValueError('driver_write_scope_unavailable')

    def scroll(self,direction):
        self._check_once()
        self._scroll_receipt=None
        require(direction in ('up','down'),'driver_scroll_direction')
        grants=self.profile.get('scroll_grants',[])
        require('scroll' in self.profile['allowed_operations'] and grants,'driver_scroll_unverified')
        self.observer.snapshot()
        def matches(grant):
            return all(sum(node.get(field)==value for _,node in self.observer.nodes)==1
                       for field,value in (grant['page_anchor'],grant['container']))
        candidates=[g for g in grants if direction in g['directions'] and matches(g)]
        require(len(candidates)==1,'driver_scroll_ambiguous')
        result=ScopedScroller(self.observer,candidates[0]).step(direction)
        self._scroll_receipt=dict(schema='android-scroll-action/1',package=self.package,
            session=fingerprint(self.session.split('/')[2]),dispatch_id=result['command'],
            direction=direction,can_scroll_more=result['can_scroll_more'],moved=result['moved'],
            logical_page=result['after']['identity']['logical_page'],
            source_viewport=result['before']['identity']['viewport_signature'],
            destination_viewport=result['after']['identity']['viewport_signature'])
        return result['can_scroll_more']

    def scroll_receipt(self,direction):
        receipt=getattr(self,'_scroll_receipt',None)
        self._scroll_receipt=None
        require(isinstance(receipt,dict) and receipt['direction']==direction,'scroll_action_receipt_missing')
        return receipt

    def exit_events(self):
        raise ValueError('driver_process_evidence_unavailable')
