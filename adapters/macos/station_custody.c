/* Process-private custody of one independently signed, dormant reservation.
 * CPython 3.12 GIL protects publication, never held as an external I/O lock. */
#define PY_SSIZE_T_CLEAN
#include "station_custody.h"
#include <math.h>
#include <string.h>
#include <unistd.h>

#ifdef WB_MANAGED_CUSTODIAN
static const WBResourceAuthority *authority(void) { return &WBEnrolledAuthority; }
#else
static const WBResourceAuthority *authority(void) { return NULL; }
#endif

int WBHasCustody(void) {
    const WBResourceAuthority *a = authority();
    return a && a->reserve && a->cancel && a->resource_digest && a->grant && a->public_pem;
}

typedef struct {
    pid_t owner;
    PyInterpreterState *interp;
    enum { FRESH, REQUESTING, HELD, REDEEMING, SPENT, CANCELLED } phase;
    double end;
    PyObject *intent, *identity, *reservation, *clock, *server;
} Slot;

static PyObject *lost(void) {
    if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "station_custody_unconfirmed");
    return NULL;
}

static Slot *slot(PyObject *self) {
    Slot *s = PyModule_GetState(self);
    if (!s || s->owner != getpid() || s->interp != PyInterpreterState_Get() || !WBHasCustody())
        return NULL;
    return s;
}

static int timely(Slot *s, double end) {
    if (!isfinite(end)) return 0;
    PyObject *now = PyObject_CallNoArgs(s->clock);
    if (!now) return 0;
    double at = PyFloat_AsDouble(now);
    Py_DECREF(now);
    return !PyErr_Occurred() && at < end;
}

PyObject *WBCustodyEnrollment(PyObject *self, PyObject *unused) {
    if (!slot(self)) return lost();
    const WBResourceAuthority *a = authority();
    if (strlen(a->resource_digest)!=64 || !*a->grant || strlen(a->public_pem)>8192)
        return lost();
    /* _enrollment verifies the release signature, image, scope digest and
     * separation of the release and resource keys before any reservation. */
    return Py_BuildValue("(ssy)", a->resource_digest, a->grant, a->public_pem);
}

PyObject *WBCustodyAuthorize(PyObject *self, PyObject *args) {
    Slot *s = slot(self);
    PyObject *body;
    double end;
    if (!s || !PyArg_ParseTuple(args,"Od",&body,&end) || !PyBytes_CheckExact(body)
        || PyBytes_GET_SIZE(body)>16384 || !timely(s,end) || s->phase!=FRESH) return lost();
    /* Use the same canonical bytes that ManagedStation checked against the
     * live lease. Retain cancellation identity before handing bytes out. */
    PyObject *json = PyImport_ImportModule("json");
    if (!json) return NULL;
    PyObject *claim = PyObject_CallMethod(json,"loads","O",body);
    Py_DECREF(json);
    if (!claim) return NULL;
    if (!PyList_CheckExact(claim) || PyList_GET_SIZE(claim)!=18
        || !PyUnicode_CheckExact(PyList_GET_ITEM(claim,8))
        || !PyUnicode_CheckExact(PyList_GET_ITEM(claim,13))
        || !PyUnicode_CheckExact(PyList_GET_ITEM(claim,14))) {
        Py_DECREF(claim);
        return lost();
    }
    PyObject *identity = PyTuple_Pack(3, PyList_GET_ITEM(claim,8),
                                     PyList_GET_ITEM(claim,13), PyList_GET_ITEM(claim,14));
    Py_DECREF(claim);
    if (!identity) return NULL;
    if (!timely(s,end) || s->phase!=FRESH) {
        Py_DECREF(identity);
        return lost();
    }
    s->intent=Py_NewRef(body);
    s->identity=identity;
    s->end=end;
    s->phase=REQUESTING;
    PyObject *pair=authority()->reserve(body,end);
    if (!pair) return lost();
    if (!PyTuple_CheckExact(pair) || PyTuple_GET_SIZE(pair)!=2
        || !PyBytes_CheckExact(PyTuple_GET_ITEM(pair,0))
        || PyBytes_GET_SIZE(PyTuple_GET_ITEM(pair,0))<1
        || PyBytes_GET_SIZE(PyTuple_GET_ITEM(pair,0))>1024
        || PyTuple_GET_ITEM(pair,1)==Py_None || !timely(s,end) || s->phase!=REQUESTING) {
        Py_DECREF(pair);
        return lost();
    }
#ifdef WB_SERVER_DECISIONS
    PyObject *decision=PyObject_CallMethod(s->server,"reserve","OOOd",body,
        PyTuple_GET_ITEM(pair,0),PyTuple_GET_ITEM(pair,1),end);
    if (decision!=Py_None || !timely(s,end) || s->phase!=REQUESTING) {
        Py_XDECREF(decision);
        Py_DECREF(pair);
        return lost();
    }
    Py_DECREF(decision);
#endif
    s->reservation=pair;
    s->phase=HELD;
    return Py_NewRef(PyTuple_GET_ITEM(pair,0));
}

PyObject *WBCustodyRedeem(PyObject *self, PyObject *args) {
    Slot *s=slot(self);
    PyObject *body, *signature;
    double end;
    if (!s || !PyArg_ParseTuple(args,"OOd",&body,&signature,&end)
        || !timely(s,end) || s->phase!=HELD || end>s->end || body!=s->intent
        || signature!=PyTuple_GET_ITEM(s->reservation,0)) return lost();
#ifdef WB_MANAGED_CUSTODIAN
    /* Irreversible even if the issuer loses its reply. Keep the pair alive
     * across a concurrent cancel, which may clear the slot during the call. */
    s->phase=REDEEMING;
    PyObject *pair=s->reservation;
    s->reservation=NULL;
    PyObject *ticket=PyTuple_GET_ITEM(pair,1);
#ifdef WB_SERVER_DECISIONS
    PyObject *decision=PyObject_CallMethod(s->server,"redeem","OOOd",body,signature,ticket,end);
    if (decision!=Py_None || !timely(s,end) || s->phase!=REDEEMING) {
        Py_XDECREF(decision);
        Py_DECREF(pair);
        return lost();
    }
    Py_DECREF(decision);
#endif
    PyObject *confirmed=WBConfirmRedemption(body,signature,ticket,end);
#ifdef WB_SERVER_DECISIONS
    int same=confirmed && PyTuple_CheckExact(confirmed) && PyTuple_GET_SIZE(confirmed)==2
        && PyTuple_GET_ITEM(confirmed,0)==ticket
        && PyBytes_CheckExact(PyTuple_GET_ITEM(confirmed,1))
        && PyBytes_GET_SIZE(PyTuple_GET_ITEM(confirmed,1))>0
        && PyBytes_GET_SIZE(PyTuple_GET_ITEM(confirmed,1))<=1024;
#else
    int same=confirmed && confirmed==ticket;
#endif
    int ok=same && !PyBool_Check(ticket)
        && timely(s,end) && s->phase==REDEEMING && slot(self)==s;
#ifdef WB_SERVER_DECISIONS
    if (ok) {
        PyObject *delivery=PyObject_CallMethod(s->server,"deliver","OOOd",body,signature,ticket,end);
        /* Never re-read the ticket to establish a new generation baseline. */
        ok=delivery && delivery!=Py_None && timely(s,end) && s->phase==REDEEMING;
        if (ok) {
            PyObject *handoff=PyTuple_Pack(3,ticket,PyTuple_GET_ITEM(confirmed,1),delivery);
            ok=handoff!=NULL;
            Py_SETREF(confirmed,handoff);
        }
        Py_XDECREF(delivery);
    }
#endif
    if (s->phase==REDEEMING) s->phase=SPENT;
    Py_DECREF(pair);
    if (!ok) {
        Py_XDECREF(confirmed);
        return lost();
    }
    return confirmed;
#else
    return lost();
#endif
}

PyObject *WBCustodyRevoke(PyObject *self, PyObject *args) {
    Slot *s=slot(self);
    PyObject *resource, *key, *nonce;
    double end;
    if (!s || !PyArg_ParseTuple(args,"UUUd",&resource,&key,&nonce,&end)
        || s->phase==FRESH || s->phase==CANCELLED
        || PyUnicode_Compare(resource,PyTuple_GET_ITEM(s->identity,0))
        || PyUnicode_Compare(key,PyTuple_GET_ITEM(s->identity,1))
        || PyUnicode_Compare(nonce,PyTuple_GET_ITEM(s->identity,2))) return lost();
    s->phase=CANCELLED;
#ifdef WB_SERVER_DECISIONS
    /* Stop locally before requesting external cancellation. Do not wait
     * for drain ahead of a possibly ambiguous issuer reservation. */
    PyObject *fence=PyObject_CallMethod(s->server,"fence","O",s->intent);
    if (fence && fence!=Py_None) {
        Py_CLEAR(fence);
        lost();
    }
    PyObject *failure=fence ? NULL : PyErr_GetRaisedException();
    Py_XDECREF(fence);
    if (!timely(s,end)) {
        if (failure) PyErr_SetRaisedException(failure);
        return lost();
    }
#else
    if (!timely(s,end)) return lost();
#endif
    PyObject *ack=authority()->cancel(s->intent,end);
#ifdef WB_SERVER_DECISIONS
    if (failure) {
        if (!ack && PyErr_Occurred()) PyException_SetContext(failure,PyErr_GetRaisedException());
        Py_XDECREF(ack);
        PyErr_SetRaisedException(failure);
        return NULL;
    }
    if (ack==Py_True) {
        PyObject *decision=PyObject_CallMethod(s->server,"cancel","Od",s->intent,end);
        if (decision!=Py_None) { Py_XDECREF(decision); Py_DECREF(ack); return lost(); }
        Py_DECREF(decision);
    }
#endif
    if (!ack) return lost();
    int ok=ack==Py_True;
    Py_DECREF(ack);
    if (!timely(s,end)) return lost();
    if (ok) Py_CLEAR(s->reservation);
    return PyBool_FromLong(ok);
}

static PyMethodDef methods[] = {
    {"enrollment", WBCustodyEnrollment, METH_NOARGS, NULL},
    {"authorize", WBCustodyAuthorize, METH_VARARGS, NULL},
    {"activate", WBCustodyRedeem, METH_VARARGS, NULL},
    {"revoke_reservation", WBCustodyRevoke, METH_VARARGS, NULL},
    {NULL, NULL, 0, NULL}
};

static int clear(PyObject *m) {
    Slot *s=PyModule_GetState(m);
    if (s) {
        Py_CLEAR(s->intent);
        Py_CLEAR(s->identity);
        Py_CLEAR(s->reservation);
        Py_CLEAR(s->clock);
        Py_CLEAR(s->server);
    }
    return 0;
}

static void dispose(void *m) { clear((PyObject *)m); }

static struct PyModuleDef port={
    PyModuleDef_HEAD_INIT,"_wb_private_custody",NULL,sizeof(Slot),methods,NULL,NULL,clear,dispose
};

PyObject *WBNewCustodyPort(void) {
    PyObject *m=PyModule_Create(&port);
    if (!m) return NULL;
    Slot *s=PyModule_GetState(m);
    s->owner=getpid();
    s->interp=PyInterpreterState_Get();
    PyObject *time=PyImport_ImportModule("time");
    if (time) {
        s->clock=PyObject_GetAttrString(time,"monotonic");
        Py_DECREF(time);
    }
    if (!s->clock) { Py_DECREF(m); return NULL; }
#ifdef WB_SERVER_DECISIONS
    PyObject *module=PyImport_ImportModule("workbench.custody_server");
    if (module) {
        s->server=PyObject_CallMethod(module,"CustodyServer",NULL);
        Py_DECREF(module);
    }
    if (!s->server) { Py_DECREF(m); return NULL; }
#endif
    return m;
}
