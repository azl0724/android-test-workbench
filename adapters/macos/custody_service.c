#define PY_SSIZE_T_CLEAN
#include "custody_service.h"
#include "custody_frozen.h"
#include <unistd.h>

#ifndef WB_CHECK_SERVICE
PyMODINIT_FUNC PyInit__workbench_custody_peer_v1(void);
static pid_t owner;

static int enabled(PyObject *flags,const char *name) {
    PyObject *v = flags ? PyObject_GetAttrString(flags,name) : NULL;
    int ok = v && PyObject_IsTrue(v)==1;
    Py_XDECREF(v);
    return ok;
}

int WBRegisterCustodyService(void) {
    if (owner || Py_IsInitialized() || PyImport_FrozenModules) return -1;
    if (PyImport_AppendInittab("_workbench_custody_peer_v1",
            PyInit__workbench_custody_peer_v1)) return -1;
    PyImport_FrozenModules = modules;
    owner = getpid();
    return 0;
}

PyObject *WBRunCustodyService(PyObject *issuer, PyObject *listener, double end) {
    if (owner!=getpid() || PyImport_FrozenModules!=modules ||
        !issuer || !listener || PyInterpreterState_Get()!=PyInterpreterState_Main()) {
        PyErr_SetString(PyExc_ValueError,"custody_service_embedding");
        return NULL;
    }
    PyObject *flags = PySys_GetObject("flags");
    if (!enabled(flags,"isolated") || !enabled(flags,"no_site") || !enabled(flags,"safe_path")) {
        PyErr_SetString(PyExc_ValueError,"custody_service_isolation");
        return NULL;
    }
    /* Do not run an ambient package or a prior module with the same name.
     * Reserve this interpreter exclusively for one service call. */
    static int consumed;
    if (consumed) {
        PyErr_SetString(PyExc_ValueError,"custody_service_consumed");
        return NULL;
    }
    consumed = 1;
    for (const struct _frozen *m = modules; m->name; ++m) {
        if (PyDict_GetItemString(PyImport_GetModuleDict(),m->name) ||
                PyImport_ImportFrozenModule(m->name)!=1) {
            if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError,"custody_service_import");
            return NULL;
        }
    }
    PyObject *service = PyImport_ImportModule("workbench.custody_service");
    if (!service) return NULL;
    PyObject *result = PyObject_CallMethod(service,"run","OOd",issuer,listener,end);
    Py_DECREF(service);
    return result;
}

#else
/* Public build check only. No incoming descriptor, issuer or command. */
int main(int argc,char **argv) {
    if (argc!=2 || strcmp(argv[1],"--check-service") || WBRegisterCustodyService()) return 2;
    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.site_import = 0;
    config.write_bytecode = 0;
    config.use_frozen_modules = 1;
    config.module_search_paths_set = 1;
    if (PyStatus_Exception(PyWideStringList_Append(&config.module_search_paths,WB_STDLIB))
        || PyStatus_Exception(PyWideStringList_Append(&config.module_search_paths,WB_DYNLOAD))
        || PyStatus_Exception(Py_InitializeFromConfig(&config))) return 2;
    PyConfig_Clear(&config);
    PyObject *result = WBRunCustodyService(Py_None,Py_None,0.0);
    if (!result) {
        PyObject *error = PyErr_GetRaisedException();
        PyObject *msg = error ? PyObject_Str(error) : NULL;
        if (msg && PyUnicode_CompareWithASCIIString(msg,"custody_service_not_enrolled")==0)
            fputs("custody_service_not_enrolled\n",stderr);
        else fputs("custody_service_check_failed\n",stderr);
        Py_XDECREF(msg);
        Py_XDECREF(error);
    }
    Py_XDECREF(result);
    Py_FinalizeEx();
    return 2;
}
#endif
