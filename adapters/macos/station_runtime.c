/* Only a separately reviewed, statically linked private build may implement
 * the custody handoff. No path, environment, inherited descriptor or setter. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <unistd.h>
extern PyObject *WBOpenManagedStation(void);
extern int WBHasCustody(void);
static PyObject *runtime;
static pid_t owner;
static PyInterpreterState *interp;

static PyObject *linked(PyObject *m, PyObject *unused) {
    return PyBool_FromLong(WBHasCustody());
}
static PyObject *open_once(void) {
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
        PyObject *value=WBOpenManagedStation();
        if (!value) return NULL;
        Py_SETREF(runtime,value);
    }
    return runtime; /* borrowed, never exported */
}
static PyObject *check_opener(PyObject *m, PyObject *unused) {
    if (!open_once()) return NULL;
    Py_RETURN_TRUE;
}
static PyObject *call(const char *method, PyObject *args) {
    if (!WBHasCustody()) {
        PyErr_SetString(PyExc_RuntimeError,"station_custodian_not_linked");
        return NULL;
    }
    if (!open_once()) return NULL;
    PyObject *fn=PyObject_GetAttrString(runtime,method);
    if (!fn) return NULL;
    PyObject *out=PyObject_CallObject(fn,args);
    Py_DECREF(fn);
    return out;
}
#define ENTRY(name) static PyObject *name(PyObject *m,PyObject *args){return call(#name,args);}
ENTRY(enrollment) ENTRY(authorize) ENTRY(activate) ENTRY(revoke_reservation)
#define METHOD(name) {#name,name,METH_VARARGS,NULL}
static PyMethodDef methods[]={{"check_opener",check_opener,METH_NOARGS,NULL},
    {"custodian_linked",linked,METH_NOARGS,NULL},METHOD(enrollment),
    METHOD(authorize),METHOD(activate),METHOD(revoke_reservation),{NULL,NULL,0,NULL}};
static struct PyModuleDef module={PyModuleDef_HEAD_INIT,"_workbench_station_v1",NULL,-1,methods};
PyMODINIT_FUNC PyInit__workbench_station_v1(void) {
    if (!owner) { owner=getpid(); interp=PyInterpreterState_Get(); }
    return PyModule_Create(&module);
}
