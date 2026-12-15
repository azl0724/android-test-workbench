"""Validate an independent lifecycle receipt. Never use a profile/log as its source."""
import time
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
            and type(exchange[3]) is int and exchange[3] == 200):
        return False
    if not _valid_start(receipt,owner):
        return False
    nonce=exchange[1]
    generation=receipt['generation']
    events=receipt['events'][START_LENGTH:]
    core=[['cleanup_dispatch',session,nonce],['peer_delete',generation,nonce],['exit',generation]]
    if events[:len(core)]!=core:
        return False
    return _owned_stops(events[len(core):],generation)


def _owned_stops(events,generation):
    # Legacy receipts use stop_owned twice. The scoped pair has one
    # registered instrumentation and one target process, never two PIDs.
    if events and any(type(e) is list and e and e[0] in
                      ('instrumentation_finished','server_exited') for e in events):
        return events==[['instrumentation_finished',HELPERS[1],generation],
                        ['terminal_idle',HELPERS[1],generation],
                        ['server_exited',HELPERS[0],generation],
                        ['terminal_idle',HELPERS[0],generation]]
    phases={pkg:'stop_owned' for pkg in HELPERS}
    for event in events:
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


START_LENGTH = 2 * len(HELPERS) + 2


def _valid_start(receipt,owner):
    # The trusted observer must confirm both idle baselines and the admitted
    # instrumentation generation before this session can be handed to a user.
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
    return not preflight and events[offset:START_LENGTH]==[
        ['start',generation,HELPERS[1]],['peer_post',generation]]


class SessionWitness:
    """Join two independent observations on an already reserved/bound channel.

    The provider is not given either wire nonce or the expected session.
    This join is not a source of Android events or a trust root.
    """
    def __init__(self, owner, channel, check, end):
        self.owner, self.channel, self.check, self.end = owner, channel, check, end
        self.start = None
        self.used = False
        self.bridge = None

    def started(self, runtime, session, nonce, deadline):
        if self.used or not nonce:
            raise ValueError('driver_helper_start_unverified')
        self.used = True
        if self.bridge is not None and self.bridge.phase != 'opened':
            raise ValueError('driver_helper_start_unverified')
        limit = min(deadline, self.end)
        self.check(limit)
        receipt = self.channel.exchange('started', {}, limit)
        self.check(limit)
        if (self.bridge is not None and receipt.get('generation') != self.bridge.generation
                or receipt.get('binding') != [self.owner, runtime.url, session]
                or receipt.get('creation_nonce') != nonce
                or not _valid_start(receipt, self.owner)
                or len(receipt['events']) != START_LENGTH):
            raise ValueError('driver_helper_start_unverified')
        self.start = receipt
        if self.bridge is not None:
            self.bridge.outer_session = session

    def __call__(self, runtime, session, exchange, deadline):
        start, self.start = self.start, None
        if self.bridge is not None and self.bridge.phase != 'deleted':
            raise ValueError('driver_helper_terminal_unverified')
        limit=min(self.end,deadline)
        self.check(limit)
        if not start or not isinstance(exchange, tuple) or len(exchange)!=4 or exchange[3]!=200:
            raise ValueError('driver_helper_terminal_unverified')
        receipt = self.channel.exchange('terminal', {}, limit)
        self.check(limit)
        if (any(receipt.get(k) != start[k] for k in ('generation','binding','creation_nonce'))
                or not terminal_confirmed(receipt,owner=self.owner,endpoint=runtime.url,
                                          session=session,exchange=exchange)
                or receipt['events'][:START_LENGTH] != start['events']):
            raise ValueError('driver_helper_terminal_unverified')
        if time.monotonic()>=limit:
            raise ValueError('driver_run_provider_deadline')
        return receipt
