"""Offline comparison of explicit completed task traces, never UI execution."""
from collections import Counter
from copy import deepcopy

from .task_sequences import repeated_sequences, comparable_signature


IDENTITY = ('task', 'package', 'start', 'data', 'completion')
CATEGORIES = {'user_action', 'observation', 'wait', 'recovery', 'retry'}


def validate(trace):
    if (not isinstance(trace, dict) or trace.get('schema') != 'android-task-trace/1' or
            not all(isinstance(trace.get(k), str) and trace[k].strip() for k in (*IDENTITY, 'version')) or
            trace.get('evidence_kind') not in {'offline_fixture', 'android_fixture', 'real_device'} or
            type(trace.get('completed')) is not bool or not isinstance(trace.get('events'), list) or
            len(trace['events']) > 1000):
        raise ValueError('invalid task trace')
    seen = set()
    if ('action_observation_complete' in trace and
            type(trace['action_observation_complete']) is not bool):
        raise ValueError('invalid action observation completeness')
    for event in trace['events']:
        if (not isinstance(event, dict) or set(event) - {'value_digest'} != {'id','category','operation','target','status'} or
                not all(isinstance(event[k], str) for k in event) or
                not event['id'] or event['id'] in seen or event['category'] not in CATEGORIES or
                event['status'] not in {'completed','execution_unknown','not_sent'} or
                not event['operation']):
            raise ValueError('invalid or duplicate trace event')
        seen.add(event['id'])


def signature(event):
    return comparable_signature(event)


def differences(a,b):
    # LCS with earliest equal steps retained: a repeated later input must not
    # steal the original input's position merely because its following block
    # is longer (SequenceMatcher's longest-block heuristic does exactly that).
    n,m=len(a),len(b)
    lengths=[[0]*(m+1) for _ in range(n+1)]
    for i in range(n-1,-1,-1):
        for j in range(m-1,-1,-1):
            lengths[i][j]=1+lengths[i+1][j+1] if a[i]==b[j] else max(lengths[i+1][j],lengths[i][j+1])
    matches=[];i=j=0
    while i<n and j<m:
        if a[i]==b[j]: matches.append((i,j));i+=1;j+=1
        elif lengths[i+1][j]>lengths[i][j+1]: i+=1
        else: j+=1
    x=y=0
    for i,j in [*matches,(n,m)]:
        if x<i or y<j:
            yield ('replace' if x<i and y<j else 'delete' if x<i else 'insert'),x,i,y,j
        x,y=i+1,j+1


def metrics(trace):
    events = trace['events']
    positioned = [(i,e) for i,e in enumerate(
        (e for e in events if e['category'] == 'user_action'), 1) if e['status'] == 'completed']
    user = [e for _,e in positioned]
    repeats = Counter(signature(e) for e in user
                      if e['operation'] in {'input','dismiss_popup','confirm'} and signature(e) is not None)
    return dict(user_actions=len(user), categories=dict(Counter(e['category'] for e in events)),
                repeated_action_sequences=repeated_sequences(events),
                repeated_interactions=[dict(operation=k[0],target=k[1],value_digest=k[2],count=n,
                    positions=[i for i,e in positioned if signature(e)==k],
                    dispatch_ids=[e['id'] for _,e in positioned if signature(e)==k]) for k,n in repeats.items() if n>1])


def compare(old, new):
    validate(old); validate(new)
    reasons = [f'{key}_mismatch' for key in IDENTITY if old[key] != new[key]]
    if old['evidence_kind'] != new['evidence_kind']: reasons.append('evidence_kind_mismatch')
    if not old['completed'] or not new['completed']: reasons.append('task_incomplete')
    if any(t.get('action_observation_complete') is not True for t in (old,new)):
        reasons.append('action_observation_incomplete')
    if any(signature(e) is None for t in (old,new) for e in t['events'] if e['category']=='user_action'):
        reasons.append('action_identity_incomplete')
    if any(e['status'] != 'completed' for t in (old,new) for e in t['events']):
        reasons.append('unresolved_event')
    result = dict(schema='android-task-comparison/1', comparable=not reasons, reasons=reasons,
        evidence_kind=old['evidence_kind'], baseline=metrics(old), current=metrics(new), changes=[],
        recorded_traces=deepcopy(dict(baseline=old, current=new)),
        note='Trace claims are not independent device evidence; no replay or exploration is performed here.')
    if reasons:
        result['exit_code'] = 2
        return result
    a = [e for e in old['events'] if e['category']=='user_action']
    b = [e for e in new['events'] if e['category']=='user_action']
    for kind,i,j,k,l in differences([signature(e) for e in a],[signature(e) for e in b]):
        if kind != 'equal':
            result['changes'].append(dict(kind=kind, baseline_positions=list(range(i+1,j+1)),
                current_positions=list(range(k+1,l+1)), baseline_events=a[i:j], current_events=b[k:l],
                after_baseline_position=i))
    result.update(user_action_delta=len(b)-len(a), exit_code=0)
    return result
