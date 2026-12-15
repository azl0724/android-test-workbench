#pragma once
#include <Python.h>

/* Static C ABI only. Called with the GIL, arguments borrowed. Return a new
 * reference or NULL with a Python exception. The issuer retains cancellation
 * by exact intent, independent of delivery. Never serialize the ticket. */
typedef enum { WB_RESERVE=0, WB_REDEEM=1, WB_CANCEL=2 } WBOperation;
typedef PyObject *WBExchangeFn(WBOperation op, PyObject *intent,
                              PyObject *reservation_signature,
                              PyObject *dormant_ticket, double monotonic_end);
typedef WBExchangeFn *WBExchange;
extern WBExchangeFn WB_AUTHENTICATED_EXCHANGE;
