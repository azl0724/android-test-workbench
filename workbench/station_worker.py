"""The station host is not a general script interpreter."""
import hashlib
import os
import sys

worker_sha = None


def interpreter():
    if 'workbench._mac_attended' not in sys.builtin_module_names:
        return sys.executable
    worker = getattr(sys, '_base_executable', None)
    if (not sys.flags.isolated or not sys.flags.no_site or not worker
            or not os.path.isabs(worker) or os.path.samefile(worker, sys.executable)):
        raise ValueError('station_worker_identity')
    with open(worker, 'rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != worker_sha:
            raise ValueError('station_worker_identity')
    return worker
