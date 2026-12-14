/* Built into the independently provisioned, isolated custodian, never
 * registered by the client launcher. No listener or signing operation. */
#define PY_SSIZE_T_CLEAN
#define WB_RECEIVER
#include <Python.h>
#include "custody_peer.h"

static PyMethodDef methods[] = {
    {"identity",authenticate,METH_VARARGS,NULL},
    {NULL,NULL,0,NULL}
};
static struct PyModuleDef module = {
    PyModuleDef_HEAD_INIT,"_workbench_custody_peer_v1",NULL,-1,methods
};
PyMODINIT_FUNC PyInit__workbench_custody_peer_v1(void) {
    return PyModule_Create(&module);
}
