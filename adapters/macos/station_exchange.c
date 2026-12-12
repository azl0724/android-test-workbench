/* Statically linked client of a separately enrolled local custodian.
 * This object owns no signing capability and registers no listener. */
#define PY_SSIZE_T_CLEAN
#include "station_exchange.h"
#include "station_custody.h"
#include <Security/Security.h>
#include <dispatch/dispatch.h>
#include <math.h>
#include <stdatomic.h>
#include <string.h>
#include <time.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

static int matches(audit_token_t token, const char *hash) {
    SecCodeRef code = NULL;
    SecRequirementRef requirement = NULL;
    CFDataRef data = CFDataCreate(NULL, (const UInt8 *)&token, sizeof token);
    if (!data) return 0;
    const void *key = kSecGuestAttributeAudit, *value = data;
    CFDictionaryRef attrs = CFDictionaryCreate(NULL, &key, &value, 1,
        &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
    CFStringRef rule = CFStringCreateWithFormat(NULL,NULL,
        CFSTR("anchor apple generic and cdhash H\"%s\""),hash);
    int ok = attrs && rule &&
        SecRequirementCreateWithString(rule,kSecCSDefaultFlags,&requirement)==errSecSuccess &&
        SecCodeCopyGuestWithAttributes(NULL,attrs,kSecCSDefaultFlags,&code)==errSecSuccess &&
        SecCodeCheckValidity(code,kSecCSDefaultFlags,requirement)==errSecSuccess;
    if (code) CFRelease(code);
    if (requirement) CFRelease(requirement);
    if (rule) CFRelease(rule);
    if (attrs) CFRelease(attrs);
    CFRelease(data);
    return ok;
}

typedef struct {
    audit_token_t token;
    char pin[41];
    dispatch_semaphore_t ready;
    atomic_uint refs;
    int verified;
} PeerCheck;

static void drop(PeerCheck *p) {
    if (atomic_fetch_sub(&p->refs,1)==1) {
        dispatch_release(p->ready);
        free(p);
    }
}

static void inspect_peer(void *context) {
    PeerCheck *p = context;
    p->verified = matches(p->token,p->pin);
    dispatch_semaphore_signal(p->ready);
    drop(p);
}

/* No PID lookup or caller supplied process token. The socket remains owned
 * by the synchronous caller. Only a positive kernel peer check permits I/O. */
static PyObject *authenticate(PyObject *unused, PyObject *args) {
    int fd;
    unsigned int expected;
    const char *hash;
    double end;
    if (!PyArg_ParseTuple(args,"iIsd",&fd,&expected,&hash,&end)) return NULL;
    if (strlen(hash)!=40 || strspn(hash,"0123456789abcdef")!=40) Py_RETURN_FALSE;
    audit_token_t token;
    socklen_t n = sizeof token;
    uid_t uid;
    gid_t gid;
    if (getpeereid(fd,&uid,&gid) || uid!=expected ||
        getsockopt(fd,SOL_LOCAL,LOCAL_PEERTOKEN,&token,&n) || n!=sizeof token)
        Py_RETURN_FALSE;
    struct timespec now;
    if (!isfinite(end) || clock_gettime(CLOCK_UPTIME_RAW,&now)) Py_RETURN_FALSE;
    double remaining = end-now.tv_sec-now.tv_nsec/1e9;
    if (remaining<=0 || remaining>30) Py_RETURN_FALSE;
    /* Security.framework may block. The worker retains only public identity
     * data and an audit token, never a socket, a request or Python memory. */
    PeerCheck *p = calloc(1,sizeof *p);
    if (!p) return PyErr_NoMemory();
    p->ready = dispatch_semaphore_create(0);
    if (!p->ready) { free(p); return PyErr_NoMemory(); }
    atomic_init(&p->refs,2);
    p->token = token;
    memcpy(p->pin,hash,sizeof p->pin);
    dispatch_time_t until = dispatch_time(DISPATCH_TIME_NOW,(int64_t)(remaining*1e9));
    int ok = 0;
    Py_BEGIN_ALLOW_THREADS
    dispatch_async_f(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),p,inspect_peer);
    if (!dispatch_semaphore_wait(p->ready,until)) ok = p->verified;
    drop(p);
    Py_END_ALLOW_THREADS
    return PyBool_FromLong(ok);
}

static PyMethodDef check = {"_check_local_peer",authenticate,METH_VARARGS,NULL};

PyObject *WB_AUTHENTICATED_EXCHANGE(WBOperation op, PyObject *intent,
        PyObject *signature, PyObject *ticket, double end) {
    const WBResourceAuthority *a = &WBEnrolledAuthority;
    if (!a->resource_digest || !a->grant || !a->public_pem ||
        !intent || !PyBytes_CheckExact(intent) ||
        (op!=WB_RESERVE && op!=WB_REDEEM && op!=WB_CANCEL) ||
        (op==WB_REDEEM ? (!signature || !ticket) : (signature || ticket))) {
        PyErr_SetString(PyExc_ValueError,"station_exchange_unenrolled");
        return NULL;
    }
    PyObject *module = PyImport_ImportModule("workbench.station_exchange");
    if (!module) return NULL;
    PyObject *auth = PyCFunction_New(&check,NULL);
    PyObject *result = auth ? PyObject_CallMethod(module,"dispatch","iOOOdssyO",
        (int)op,intent,signature ? signature : Py_None,ticket ? ticket : Py_None,
        end,a->resource_digest,a->grant,a->public_pem,auth) : NULL;
    Py_XDECREF(auth);
    Py_DECREF(module);
    return result;
}
