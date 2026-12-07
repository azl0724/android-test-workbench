"""Validate an independent lifecycle receipt. Never use a profile/log as its source."""
HELPERS = ('io.appium.uiautomator2.server', 'io.appium.uiautomator2.server.test')


def trusted_receipt(runtime, lease, session):
    # No authenticated device-side end-state observer in this release.
    return None


def terminal_confirmed(receipt, *, owner, endpoint, session):
    if not all(isinstance(v,str) and v for v in (owner, endpoint, session)):
        return False
    if not isinstance(receipt,dict) or receipt.get('binding') != [owner,endpoint,session]:
        return False
    # The trusted observer must independently confirm an idle baseline, the
    # admitted instrumentation generation, peer DELETE and both helper ends.
    generation = receipt.get('generation')
    if not isinstance(generation,str) or not generation:
        return False
    expected = ([['baseline_idle',pkg] for pkg in HELPERS] +
                [['preflight_stop_idle',pkg] for pkg in HELPERS] +
                [['start',generation,HELPERS[1]],['peer_post',generation],
                 ['peer_delete',generation],['exit',generation]] +
                [['stop_owned',pkg,generation] for pkg in HELPERS] +
                [['terminal_idle',pkg,generation] for pkg in HELPERS])
    return receipt.get('events') == expected
