/* Statically linked client of a separately enrolled local custodian.
 * This object owns no signing capability and registers no listener. */
#define PY_SSIZE_T_CLEAN
#include "station_exchange.h"
#include "station_custody.h"
#include "custody_peer.h"

static PyMethodDef check = {"_check_local_peer",authenticate,METH_VARARGS,NULL};

PyObject *WB_AUTHENTICATED_EXCHANGE(WBOperation op, PyObject *intent,
        PyObject *signature, PyObject *ticket, double end) {
    const WBResourceAuthority *a = &WBEnrolledAuthority;
    if (!a->resource_digest || !a->grant || !a->public_pem ||
        !intent || !PyBytes_CheckExact(intent) ||
        (op!=WB_RESERVE && op!=WB_REDEEM && op!=WB_CANCEL) ||
        (op==WB_REDEEM ? (!signature || !ticket) : (signature || ticket))) {
        PyErr_SetString(PyExc_ValueError,"station_exchange_unenrolled");
        return NULL;
    }
    PyObject *module = PyImport_ImportModule("workbench.station_exchange");
    if (!module) return NULL;
    PyObject *auth = PyCFunction_New(&check,NULL);
    PyObject *result = auth ? PyObject_CallMethod(module,"dispatch","iOOOdssyO",
        (int)op,intent,signature ? signature : Py_None,ticket ? ticket : Py_None,
        end,a->resource_digest,a->grant,a->public_pem,auth) : NULL;
    Py_XDECREF(auth);
    Py_DECREF(module);
    return result;
}
