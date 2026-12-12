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
#endif

int WBHasCustody(void);
PyObject *WBNewCustodyPort(void);
