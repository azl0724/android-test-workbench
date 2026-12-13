#define PY_SSIZE_T_CLEAN
#include "custody_service.h"
#include "custody_frozen.h"
#include <unistd.h>
#include <launch.h>
#include <fcntl.h>
#include <sys/socket.h>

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

/* Only handed to the frozen owner after registration. No bind, discovery,
 * caller-selected descriptor or launchd job manipulation. */
static PyObject *take_listener(PyObject *self, PyObject *unused) {
    int *fds = NULL;
    size_t count = 0;
    int err = launch_activate_socket("WorkbenchCustody", &fds, &count);
    if (err) {
        errno = err;
        return PyErr_SetFromErrno(PyExc_OSError);
    }
    PyObject *result = NULL;
    if (count==1) {
        struct sockaddr_storage addr;
        socklen_t len = sizeof(addr);
        int flags = fcntl(fds[0], F_GETFL), type = 0;
        socklen_t size = sizeof(type);
        if (flags>=0 && (flags & O_NONBLOCK) &&
            getsockopt(fds[0],SOL_SOCKET,SO_TYPE,&type,&size)==0 && type==SOCK_STREAM &&
            getsockname(fds[0],(struct sockaddr *)&addr,&len)==0 && addr.ss_family==AF_UNIX) {
            PyObject *module = PyImport_ImportModule("socket");
            if (module) {
                result = PyObject_CallMethod(module,"fromfd","iii",fds[0],AF_UNIX,SOCK_STREAM);
                Py_DECREF(module);
            }
        }
    }
    for (size_t i=0;i<count;i++) close(fds[i]);
    free(fds);
    if (!result && !PyErr_Occurred())
        PyErr_SetString(PyExc_ValueError,"custody_owner_listener");
    return result;
}

static PyObject *run_service(PyObject *issuer, PyObject *listener, double end, int managed) {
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
    const char *method = managed==2 ? "run_product" : managed ? "run_owner" : "run";
    PyObject *result = PyObject_CallMethod(service,method,
                                           "OOd",issuer,listener,end);
    Py_DECREF(service);
    return result;
}

PyObject *WBRunCustodyService(PyObject *issuer, PyObject *listener, double end) {
    return run_service(issuer,listener,end,0);
}

static PyObject *run_managed(PyObject *issuer, double end, int managed) {
    static PyMethodDef method = {"take_listener",take_listener,METH_NOARGS,NULL};
    PyObject *take = PyCFunction_New(&method,NULL);
    if (!take) return NULL;
    PyObject *result = run_service(issuer,take,end,managed);
    Py_DECREF(take);
    return result;
}

PyObject *WBRunCustodyOwner(PyObject *issuer, double end) {
    return run_managed(issuer,end,1);
}

PyObject *WBRunProductOwner(PyObject *hardware, double end) {
    return run_managed(hardware,end,2);
}

#else
/* Public build check only. No incoming descriptor, issuer or command. */
int main(int argc,char **argv) {
    if (argc!=2 || (strcmp(argv[1],"--check-service") && strcmp(argv[1],"--check-owner"))
        || WBRegisterCustodyService()) return 2;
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
    PyObject *result = !strcmp(argv[1],"--check-owner") ? WBRunCustodyOwner(Py_None,0.0)
                                                        : WBRunCustodyService(Py_None,Py_None,0.0);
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
