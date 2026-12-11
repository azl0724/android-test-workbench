/* One-purpose CPython host. Never pass the invocation to Py_Main. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <mach-o/dyld.h>
#include <limits.h>
#include <stdlib.h>
#include "station_inputs.h"

PyMODINIT_FUNC PyInit__mac_attended(void);
#ifdef WB_LINKED_STATION
/* A private build must supply a reviewed static object, never dlopen. */
PyMODINIT_FUNC PyInit__workbench_release_v1(void);
PyMODINIT_FUNC PyInit__workbench_station_v1(void);
#endif

static void checked(PyStatus status) {
    if (PyStatus_Exception(status)) Py_ExitStatusException(status);
}

int main(int argc, char **argv) {
    char image[PATH_MAX], resolved[PATH_MAX];
    uint32_t size = sizeof image;
    if (_NSGetExecutablePath(image, &size) || !realpath(image, resolved)) return 2;
    PyPreConfig pre;
    PyPreConfig_InitIsolatedConfig(&pre);
    pre.utf8_mode = 1;
    checked(Py_PreInitialize(&pre));
    if (PyImport_AppendInittab("workbench._mac_attended", PyInit__mac_attended)) return 2;
#ifdef WB_LINKED_STATION
    if (PyImport_AppendInittab("_workbench_release_v1", PyInit__workbench_release_v1)) return 2;
    if (PyImport_AppendInittab("_workbench_station_v1", PyInit__workbench_station_v1)) return 2;
#endif
    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.parse_argv = 0;
    config.site_import = 0;
    config.write_bytecode = 0;
    config.module_search_paths_set = 1;
    checked(PyWideStringList_Append(&config.module_search_paths, WB_STDLIB));
    checked(PyWideStringList_Append(&config.module_search_paths, WB_DYNLOAD));
    checked(PyConfig_SetBytesString(&config, &config.home, WB_PREFIX));
    checked(PyConfig_SetBytesString(&config, &config.executable, resolved));
    checked(PyConfig_SetBytesString(&config, &config.base_executable, WB_WORKER));
    checked(PyConfig_SetBytesArgv(&config, argc, argv));
    checked(Py_InitializeFromConfig(&config));
    PyConfig_Clear(&config);
    int rc = PyRun_SimpleString(WB_ENTRY);
    if (Py_FinalizeEx() < 0) return 2;
    return rc == 0 ? 0 : 2;
}
