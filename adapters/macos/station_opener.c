/* Product-owned opener. The four custody calls are strong link dependencies
 * of a provisioned build, not a runtime provider/plugin lookup. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>

#include "station_custody.h"

PyObject *WBOpenManagedStation(void) {
    /* No sys.modules entry, ambient file, inherited FD or external factory.
     * Constructing the runtime must not even read an enrollment. */
    PyObject *port = WBNewCustodyPort();
    if (!port) return NULL;
    PyObject *module = PyImport_ImportModule("workbench.station_runtime");
    PyObject *cls = module ? PyObject_GetAttrString(module, "ManagedStation") : NULL;
    PyObject *station = cls ? PyObject_CallFunctionObjArgs(cls, port, Py_True, NULL) : NULL;
    Py_XDECREF(cls);
    Py_XDECREF(module);
    Py_DECREF(port);
    return station;
}
