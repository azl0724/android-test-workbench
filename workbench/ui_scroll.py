"""One explicitly scoped container gesture; no DFS coverage is inferred here."""
from .ui_elements import fingerprint
from .driver_errors import Halt
from urllib.parse import unquote


class ScopedScroller:
    def __init__(self, observer, grant):
        fields = {'package','authorization_ref','page_anchor','container','same_page','directions'}
        if (not isinstance(grant,dict) or set(grant)!=fields or
                grant['package']!=observer.package or grant['same_page'] is not True or
                not isinstance(grant['authorization_ref'],str) or not grant['authorization_ref'] or
                not isinstance(grant['directions'],list) or not grant['directions'] or
                any(d not in ('up','down') for d in grant['directions'])):
            raise Halt('scroll_grant_invalid')
        for key in ('page_anchor','container'):
            s=grant[key]
            if (not isinstance(s,list) or len(s)!=2 or s[0] not in ('resource-id','content-desc') or
                    not isinstance(s[1],str) or not s[1]):
                raise Halt('scroll_grant_selector_invalid')
        self.observer=observer
        self.grant={k:list(v) if isinstance(v,list) else v for k,v in grant.items()}

    def step(self,direction,*,category='user_action',expected_page=None):
        if direction not in self.grant['directions'] or category not in ('user_action','recovery'):
            raise Halt('scroll_direction_not_admitted')
        o=self.observer
        o.http.check_business()
        before=o.inspect_viewport(self.grant['page_anchor'],self.grant['container'])
        if before['identity'].get('ancestry_verified') is not True:
            raise Halt('scroll_ancestry_unverified')
        if expected_page is not None and before['identity']['logical_page']!=expected_page:
            raise Halt('viewport_restore_page_mismatch')
        refs=[ref for ref,_ in o.nodes if fingerprint(ref)==before['identity']['container_element_hash']]
        if len(refs)!=1:
            raise Halt('scroll_container_stale')
        o.guard()
        result=o.http.request('POST',o.session+'/execute/sync',
            {'script':'mobile: scrollGesture','args':[{'elementId':refs[0],
                'direction':direction,'percent':0.75}]},category=category)
        command=o.http.last_completed_dispatch
        if not isinstance(result,dict) or type(result.get('value')) is not bool:
            raise Halt('scroll_acknowledgement_missing')
        after=o.inspect_viewport(self.grant['page_anchor'],self.grant['container'])
        if (after['identity'].get('ancestry_verified') is not True or
                before['identity']['logical_page']!=after['identity']['logical_page']):
            raise Halt('scroll_page_mismatch')
        moved=before['identity']['viewport_signature']!=after['identity']['viewport_signature']
        if not moved and result['value']:
            raise Halt('scroll_no_progress')
        step=dict(before=before,after=after,command=command,direction=direction,
                  moved=moved,can_scroll_more=result['value'],same_page_verified=True)
        o.http.journal.append('scroll_result',package=o.package,
                              session=fingerprint(unquote(o.session.split('/')[2])),step=step)
        return step

    def restore(self, target, *, max_gestures=10):
        """Find an exact prior viewport; never click a merely similar row.

        Rewind to the top then scan down, bounded by both gesture count and the
        shared HTTP/time budget. The caller still revalidates before any tap.
        """
        if type(max_gestures) is not int or not 0 <= max_gestures <= 50:
            raise Halt('viewport_restore_limit_invalid')
        identity=target.get('identity',{}) if isinstance(target,dict) else {}
        keys=('logical_page','viewport_signature','descendant_signature')
        if (identity.get('ancestry_verified') is not True or
                any(not isinstance(identity.get(k),str) or len(identity[k])!=64 or
                    any(c not in '0123456789abcdef' for c in identity[k]) for k in keys)):
            raise Halt('viewport_restore_target_invalid')
        o=self.observer;o.http.check_business()
        current=o.inspect_viewport(self.grant['page_anchor'],self.grant['container'])
        steps=[]
        def matches():
            actual=current['identity']
            if actual.get('ancestry_verified') is not True or actual.get('logical_page')!=identity['logical_page']:
                raise Halt('viewport_restore_page_mismatch')
            return all(actual.get(k)==identity[k] for k in keys)
        if matches():return dict(observation=current,steps=steps)
        for direction in ('up','down'):
            while True:
                if len(steps)>=max_gestures:
                    raise Halt('viewport_restore_limit')
                step=self.step(direction,category='recovery',expected_page=identity['logical_page'])
                steps.append(step);current=step['after']
                if matches():return dict(observation=current,steps=steps)
                if not step['can_scroll_more']:break
        raise Halt('viewport_restore_item_mismatch')
