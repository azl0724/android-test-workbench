"""Verify independent issuer acknowledgements. This is not a signing API."""
from .station_deployment import _budget, _encode, _require, _sha, _verify


def _message(operation, intent, signature):
    _require(type(intent) is bytes and 0 < len(intent) <= 16384)
    if operation == 'redeem':
        _require(type(signature) is bytes and 0 < len(signature) <= 1024)
        proof = _sha(signature)
    else:
        _require(operation == 'cancel' and signature is None)
        proof = None
    return _encode(['workbench.custody-ack/1', operation, _sha(intent), proof])


def verify(public, operation, intent, signature, acknowledgement, end):
    _budget(end)
    message = _message(operation, intent, signature)
    _verify(public, message, acknowledgement, lambda: _budget(end))
    _budget(end)
    return True
