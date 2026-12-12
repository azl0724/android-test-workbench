/* Only a separately reviewed, statically linked private build may implement
 * the custody handoff. No path, environment, inherited descriptor or setter. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <unistd.h>
#ifdef WB_MANAGED_CUSTODIAN
extern PyObject *WBOpenManagedStation(void); /* new reference; no device I/O */
#else
static PyObject *WBOpenManagedStation(void) {
    PyErr_SetString(PyExc_RuntimeError,"station_custodian_not_linked");
    return NULL;
}
#endif
static PyObject *runtime;
static pid_t owner;
static PyInterpreterState *interp;

static PyObject *linked(PyObject *m, PyObject *unused) {
#ifdef WB_MANAGED_CUSTODIAN
    Py_RETURN_TRUE;
#else
    Py_RETURN_FALSE;
#endif
}
static PyObject *call(const char *method, PyObject *args) {
    if (owner!=getpid() || interp!=PyInterpreterState_Get()) {
        PyErr_SetString(PyExc_RuntimeError,"station_process_changed");
        return NULL;
    }
    if (runtime==Py_None) {
        PyErr_SetString(PyExc_RuntimeError,"station_custodian_unavailable");
        return NULL;
    }
    if (!runtime) {
        /* Consume the opener once even if it fails or re-enters. */
        runtime=Py_NewRef(Py_None);
        PyObject *provider=WBOpenManagedStation();
        if (!provider) return NULL;
        PyObject *module=PyImport_ImportModule("workbench.station_runtime");
        PyObject *cls=module?PyObject_GetAttrString(module,"ManagedStation"):NULL;
        PyObject *value=cls?PyObject_CallOneArg(cls,provider):NULL;
        Py_XDECREF(cls); Py_XDECREF(module); Py_DECREF(provider);
        if (!value) return NULL;
        Py_SETREF(runtime,value);
    }
    PyObject *fn=PyObject_GetAttrString(runtime,method);
    if (!fn) return NULL;
    PyObject *out=PyObject_CallObject(fn,args);
    Py_DECREF(fn);
    return out;
}
#define ENTRY(name) static PyObject *name(PyObject *m,PyObject *args){return call(#name,args);}
ENTRY(enrollment) ENTRY(authorize) ENTRY(activate) ENTRY(revoke_reservation)
#define METHOD(name) {#name,name,METH_VARARGS,NULL}
static PyMethodDef methods[]={{"custodian_linked",linked,METH_NOARGS,NULL},METHOD(enrollment),
    METHOD(authorize),METHOD(activate),METHOD(revoke_reservation),{NULL,NULL,0,NULL}};
static struct PyModuleDef module={PyModuleDef_HEAD_INIT,"_workbench_station_v1",NULL,-1,methods};
PyMODINIT_FUNC PyInit__workbench_station_v1(void) {
    if (!owner) { owner=getpid(); interp=PyInterpreterState_Get(); }
    return PyModule_Create(&module);
}
