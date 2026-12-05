"""Driver-layer stop signal; no dependency on the DFS fixture coordinator."""


class Halt(Exception):
    pass
