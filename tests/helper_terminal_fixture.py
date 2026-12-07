def owned_end(runtime, lease, session):
    # Independent host fixture facts; do not bypass the production validator.
    a,b='io.appium.uiautomator2.server','io.appium.uiautomator2.server.test'
    return dict(binding=['fixture-lease','fixture-endpoint',session], generation='G',
                events=[['baseline_idle',a,'fixture-lease'],['baseline_idle',b,'fixture-lease'],
                        ['preflight_stop_idle',a,'fixture-lease'],['preflight_stop_idle',b,'fixture-lease'],
                        ['start','G',b],['peer_post','G'],
                        ['cleanup_dispatch',session,'a'*32],['peer_delete','G','a'*32],['exit','G'],['stop_owned',a,'G'],['stop_owned',b,'G'],
                        ['terminal_idle',a,'G'],['terminal_idle',b,'G']])
