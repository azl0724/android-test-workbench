/* Product-owned opener. The four custody calls are strong link dependencies
 * of a provisioned build, not a runtime provider/plugin lookup. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>

#ifdef WB_MANAGED_CUSTODIAN
extern PyObject *WBCustodyEnrollment(PyObject *, PyObject *);
extern PyObject *WBCustodyAuthorize(PyObject *, PyObject *);
extern PyObject *WBCustodyRedeem(PyObject *, PyObject *);
extern PyObject *WBCustodyRevoke(PyObject *, PyObject *);
static PyMethodDef custody[] = {
    {"enrollment", WBCustodyEnrollment, METH_NOARGS, NULL},
    {"authorize", WBCustodyAuthorize, METH_VARARGS, NULL},
    {"activate", WBCustodyRedeem, METH_VARARGS, NULL},
    {"revoke_reservation", WBCustodyRevoke, METH_VARARGS, NULL},
    {NULL, NULL, 0, NULL}
};
#endif

int WBHasCustody(void) {
#ifdef WB_MANAGED_CUSTODIAN
    return 1;
#else
    return 0;
#endif
}

PyObject *WBOpenManagedStation(void) {
    /* No sys.modules entry, ambient file, inherited FD or external factory.
     * Constructing the runtime must not even read an enrollment. */
    PyObject *port = PyModule_New("_wb_private_custody");
    if (!port) return NULL;
#ifdef WB_MANAGED_CUSTODIAN
    if (PyModule_AddFunctions(port, custody) < 0) {
        Py_DECREF(port);
        return NULL;
    }
#endif
    PyObject *module = PyImport_ImportModule("workbench.station_runtime");
    PyObject *cls = module ? PyObject_GetAttrString(module, "ManagedStation") : NULL;
    PyObject *station = cls ? PyObject_CallOneArg(cls, port) : NULL;
    Py_XDECREF(cls);
    Py_XDECREF(module);
    Py_DECREF(port);
    return station;
}
