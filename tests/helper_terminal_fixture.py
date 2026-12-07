def owned_end(runtime, lease, session):
    # Independent host fixture facts; do not bypass the production validator.
    a,b='io.appium.uiautomator2.server','io.appium.uiautomator2.server.test'
    return dict(binding=['fixture-lease','fixture-endpoint',session], generation='G',
                events=[['baseline_idle',a],['baseline_idle',b],['preflight_stop_idle',a],
                        ['preflight_stop_idle',b],['start','G',b],['peer_post','G'],
                        ['peer_delete','G'],['exit','G'],['stop_owned',a,'G'],['stop_owned',b,'G'],
                        ['terminal_idle',a,'G'],['terminal_idle',b,'G']])
