"""Driver-layer stop signal; no dependency on the DFS fixture coordinator."""


class Halt(Exception):
    pass


# Only fixed product decisions may leave the private transport boundary.
ACTION_REASONS=frozenset(('execution_unknown','operation_limit','time_limit','device_quarantined',
    'transport_closed','window_out_of_scope','action_acknowledgement_missing','webdriver_http_error',
    'driver_run_binding_unverified','driver_run_lease_changed','driver_run_selection_changed',
    'resource_console_changed','driver_run_binding_expired','guest_selection_peer_changed',
    'driver_run_binding_released','driver_run_provider_deadline'))


def public_action_reason(error):
    if isinstance(error,Halt) and str(error) in ACTION_REASONS:
        return str(error)
    return type(error).__name__
