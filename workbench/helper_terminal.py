"""Validate an independent lifecycle receipt. Never use a profile/log as its source."""
HELPERS = ('io.appium.uiautomator2.server', 'io.appium.uiautomator2.server.test')


def trusted_receipt(runtime, lease, session):
    # No authenticated device-side end-state observer in this release.
    return None


def terminal_confirmed(receipt, *, owner, endpoint, session, exchange=None):
    if not all(isinstance(v,str) and v for v in (owner, endpoint, session)):
        return False
    if not isinstance(receipt,dict) or receipt.get('binding') != [owner,endpoint,session]:
        return False
    if not (isinstance(exchange,tuple) and len(exchange)==4 and exchange[0]==session
            and isinstance(exchange[1],str) and len(exchange[1])==32
            and isinstance(exchange[2],str) and exchange[2].startswith('http-')
            and type(exchange[3]) is int and 200 <= exchange[3] < 300):
        return False
    nonce=exchange[1]
    # The trusted observer must independently confirm an idle baseline, the
    # admitted instrumentation generation, peer DELETE and both helper ends.
    generation = receipt.get('generation')
    if not isinstance(generation,str) or not generation:
        return False
    events=receipt.get('events')
    if not isinstance(events,list):
        return False
    # Each helper has its own idle -> STOP proof under this lease. Across
    # helpers the callbacks may interleave; neither package covers the other.
    preflight={pkg:'baseline_idle' for pkg in HELPERS}
    offset=2*len(preflight)
    for event in events[:offset]:
        if not isinstance(event,list) or len(event)!=3:
            return False
        phase,pkg,claim=event
        if not isinstance(pkg,str) or pkg not in preflight or phase!=preflight[pkg] or claim!=owner:
            return False
        if phase=='baseline_idle':
            preflight[pkg]='preflight_stop_idle'
        else:
            del preflight[pkg]
    core=[['start',generation,HELPERS[1]],['peer_post',generation],
          ['cleanup_dispatch',session,nonce],['peer_delete',generation,nonce],['exit',generation]]
    if preflight or events[offset:offset+len(core)]!=core:
        return False
    phases={pkg:'stop_owned' for pkg in HELPERS}
    for event in events[offset+len(core):]:
        if not isinstance(event,list) or len(event)!=3:
            return False
        phase,pkg,observed=event
        if (not isinstance(pkg,str) or pkg not in phases or phase!=phases[pkg]
                or observed!=generation):
            return False
        if phase=='stop_owned':
            phases[pkg]='terminal_idle'
        else:
            del phases[pkg]
    return not phases
