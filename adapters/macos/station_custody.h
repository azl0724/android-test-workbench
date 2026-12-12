#pragma once
#include <Python.h>

/* Private static link only. No key material other than the public verifier.
 * reserve returns a new (signature bytes, dormant ticket) reference. It must
 * independently authorize the exact intent and make no Android calls.
 * cancel must fence even an in-flight or ambiguously delivered reservation
 * by exact intent bytes; True only after independent acknowledgement. */
typedef struct {
    const char *resource_digest;
    const char *grant;
    const char *public_pem;
    PyObject *(*reserve)(PyObject *intent, double end);
    PyObject *(*cancel)(PyObject *intent, double end);
} WBResourceAuthority;
#ifdef WB_MANAGED_CUSTODIAN
extern const WBResourceAuthority WBEnrolledAuthority;
/* Separate strong symbol: an older reserve/cancel-only object must not link
 * as a redeemer. Inputs are borrowed, exact objects from the reservation.
 * The same independent issuer must atomically consume the intent once,
 * subject to its cancellation fence and deadline. Return a new reference
 * to that same ticket only on success. In the sealed WB_SERVER_DECISIONS
 * build return (same ticket, exact verified redeem acknowledgement).
 * No Android or transport operations. */
PyObject *WBConfirmRedemption(PyObject *intent, PyObject *signature,
                              PyObject *ticket, double end);
#endif

int WBHasCustody(void);
PyObject *WBNewCustodyPort(void);
