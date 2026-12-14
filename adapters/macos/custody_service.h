#pragma once
#include <Python.h>

/* Dedicated isolated 3.12 interpreter. Register before Py_Initialize.
 * Run once with the GIL on the owner thread. Both references are borrowed,
 * exclusively from the trusted embedding process. NULL means an error. */
int WBRegisterCustodyService(void);
PyObject *WBRunCustodyService(PyObject *issuer, PyObject *listener, double end);
/* Same exclusive interpreter. Takes only the owner's preconfigured
 * WorkbenchCustody launchd listener after enrollment checks. */
PyObject *WBRunCustodyOwner(PyObject *issuer, double end);
PyObject *WBRunProductOwner(PyObject *hardware, double end);
