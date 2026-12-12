/* Product custody client. No runtime registration, key import or signing.
 * The private distribution provides a reviewed, already authenticated
 * exchange plus public enrollment constants at compile time only. */
#define PY_SSIZE_T_CLEAN
#include "station_custody.h"
#include <math.h>
#include <time.h>

#include "station_exchange.h"

#if defined(WB_STATIC_EXCHANGE)
/* Data only, generated in the private build directory. The symbol name
 * comes from the product ABI, never from the input directory. */
#include <wb_enrollment_data.h>
static WBExchange const exchange = &WB_AUTHENTICATED_EXCHANGE;
_Static_assert(sizeof(WB_RESOURCE_DIGEST)==65, "resource digest");
#elif defined(WB_PRIVATE_ENROLLMENT)
#include "station_enrollment_private.h"
static WBExchange const exchange = &WB_AUTHENTICATED_EXCHANGE;
_Static_assert(sizeof(WB_RESOURCE_DIGEST)==65, "resource digest");
#else
#define WB_RESOURCE_DIGEST NULL
#define WB_GRANT NULL
#define WB_ISSUER_PEM NULL
static WBExchange const exchange = NULL;
#endif

static PyObject *unconfirmed(void) {
    if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "station_issuer_unconfirmed");
    return NULL;
}

static int current(double end) {
    struct timespec now;
    /* CPython 3.12 Darwin monotonic uses mach_absolute_time, not wall time. */
    return exchange && isfinite(end) && !clock_gettime(CLOCK_UPTIME_RAW, &now)
        && now.tv_sec + now.tv_nsec / 1e9 < end;
}

/* All arguments borrowed. A reply is a new reference, never an authority
 * selected by Python. Cancellation uses only the original intent and
 * remains possible even when neither signature nor ticket was returned. */
static PyObject *request(WBOperation op, PyObject *body, PyObject *sig,
                         PyObject *ticket, double end) {
    if (!PyBytes_CheckExact(body) || !current(end)) return unconfirmed();
    PyObject *reply=exchange(op,body,sig,ticket,end);
    if (!reply) return unconfirmed();
    if (!current(end)) goto fail;
    if (op==WB_RESERVE) {
        /* WBCustodyAuthorize validates the pair; both existing verifier
         * passes must still succeed before a ticket can be redeemed. */
        if (!PyTuple_CheckExact(reply) || PyTuple_GET_SIZE(reply)!=2 ||
            !PyBytes_CheckExact(PyTuple_GET_ITEM(reply,0)) ||
            PyTuple_GET_ITEM(reply,1)==Py_None || PyBool_Check(PyTuple_GET_ITEM(reply,1)))
            goto fail;
        return reply;
    }
    if (!PyBytes_CheckExact(reply) || !PyBytes_GET_SIZE(reply) || PyBytes_GET_SIZE(reply)>1024)
        goto fail;
    PyObject *module=PyImport_ImportModule("workbench.station_receipt");
    if (!module) goto fail;
    PyObject *ok=PyObject_CallMethod(module,"verify","ysOOOd",
        WBEnrolledAuthority.public_pem, op==WB_REDEEM?"redeem":"cancel",
        body, sig ? sig : Py_None, reply, end);
    Py_DECREF(module);
    if (!ok) goto fail;
    int confirmed=ok==Py_True;
    Py_DECREF(ok);
    if (!confirmed || !current(end)) goto fail;
#ifdef WB_SERVER_DECISIONS
    /* Preserve the exact independently verified response. Never re-request
     * it, synthesize one from the ticket, or expose the raw intent. */
    if (op==WB_REDEEM) {
        PyObject *result=PyTuple_Pack(2,ticket,reply);
        Py_DECREF(reply);
        return result;
    }
#endif
    Py_DECREF(reply);
    return Py_NewRef(op==WB_REDEEM ? ticket : Py_True);
fail:
    Py_DECREF(reply);
    return unconfirmed();
}

static PyObject *reserve(PyObject *body, double end) {
    return request(WB_RESERVE,body,NULL,NULL,end);
}

static PyObject *cancel(PyObject *body, double end) {
    return request(WB_CANCEL,body,NULL,NULL,end);
}

PyObject *WBConfirmRedemption(PyObject *body, PyObject *signature, PyObject *ticket, double end) {
    if (!PyBytes_CheckExact(signature) || !ticket || ticket==Py_None || PyBool_Check(ticket))
        return unconfirmed();
    return request(WB_REDEEM,body,signature,ticket,end);
}

const WBResourceAuthority WBEnrolledAuthority = {
    WB_RESOURCE_DIGEST, WB_GRANT, WB_ISSUER_PEM, reserve, cancel
};
