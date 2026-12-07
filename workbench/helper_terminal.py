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
    expected = ([['baseline_idle',pkg] for pkg in HELPERS] +
                [['preflight_stop_idle',pkg] for pkg in HELPERS] +
                [['start',generation,HELPERS[1]],['peer_post',generation],
                 ['cleanup_dispatch',session,nonce],['peer_delete',generation,nonce],['exit',generation]])
    events=receipt.get('events')
    if not isinstance(events,list) or events[:len(expected)]!=expected:
        return False
    phases={pkg:'stop_owned' for pkg in HELPERS}
    for event in events[len(expected):]:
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
