#pragma once
#include <Security/Security.h>
#include <dispatch/dispatch.h>
#include <math.h>
#include <stdatomic.h>
#include <string.h>
#include <time.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>
#include "custody_budget.h"

static int matches(audit_token_t token, const char *hash) {
    SecCodeRef code = NULL;
    SecRequirementRef requirement = NULL;
    CFDataRef data = CFDataCreate(NULL, (const UInt8 *)&token, sizeof token);
    if (!data) return 0;
    const void *key = kSecGuestAttributeAudit, *value = data;
    CFDictionaryRef attrs = CFDictionaryCreate(NULL, &key, &value, 1,
        &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
#ifdef WB_FIRST_DEV_PEER
    /* Separate build only. The expected CDHash comes from the independently
     * verified signed manifest, never from a peer or an environment option. */
#ifdef WB_RECEIVER
    CFStringRef rule=CFStringCreateWithFormat(NULL,NULL,
        CFSTR("identifier \"org.workbench.first.host\" and cdhash H\"%s\""),hash);
#else
    CFStringRef rule=CFStringCreateWithFormat(NULL,NULL,
        CFSTR("identifier \"org.workbench.first.owner\" and cdhash H\"%s\""),hash);
#endif
#else
    CFStringRef rule = CFStringCreateWithFormat(NULL,NULL,
        CFSTR("anchor apple generic and cdhash H\"%s\""),hash);
#endif
    int ok = attrs && rule &&
        SecRequirementCreateWithString(rule,kSecCSDefaultFlags,&requirement)==errSecSuccess &&
        SecCodeCopyGuestWithAttributes(NULL,attrs,kSecCSDefaultFlags,&code)==errSecSuccess &&
        SecCodeCheckValidity(code,kSecCSDefaultFlags,requirement)==errSecSuccess;
#ifdef WB_FIRST_DEV_PEER
    CFDictionaryRef info=NULL;
    int flags=0;
    if (ok) {
        ok=SecCodeCopySigningInformation(code,kSecCSSigningInformation,&info)==errSecSuccess && info;
        CFNumberRef value=ok ? CFDictionaryGetValue(info,kSecCodeInfoFlags) : NULL;
        ok=value && CFGetTypeID(value)==CFNumberGetTypeID() &&
            CFNumberGetValue(value,kCFNumberIntType,&flags) && (flags&kSecCodeSignatureAdhoc);
    }
    if (info) CFRelease(info);
#endif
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
#ifdef WB_FIRST_DEV_PEER
    if (!expected || expected!=getuid() || getuid()!=geteuid()) Py_RETURN_FALSE;
#endif
    struct timespec now;
    if (clock_gettime(CLOCK_UPTIME_RAW,&now) || !peer_wait_ns(end,now)) Py_RETURN_FALSE;
    const double auth_end = fmin(end,now.tv_sec+now.tv_nsec/1e9+30.0);
    /* Security.framework may block. The worker retains only public identity
     * data and an audit token, never a socket, a request or Python memory. */
    PeerCheck *p = calloc(1,sizeof *p);
    if (!p) return PyErr_NoMemory();
    p->ready = dispatch_semaphore_create(0);
    if (!p->ready) { free(p); return PyErr_NoMemory(); }
    atomic_init(&p->refs,2);
    p->token = token;
    memcpy(p->pin,hash,sizeof p->pin);
    int ok = 0;
    Py_BEGIN_ALLOW_THREADS
    dispatch_async_f(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),p,inspect_peer);
    /* Anchor before sampling: no prep/scheduling delay can be added back
     * to the original operation's deadline. */
    dispatch_time_t anchor = dispatch_time(DISPATCH_TIME_NOW,0);
    int64_t ns = clock_gettime(CLOCK_UPTIME_RAW,&now) ? 0 : peer_wait_ns(auth_end,now);
    if (ns>0 && !dispatch_semaphore_wait(p->ready,dispatch_time(anchor,ns)))
        ok = p->verified;
    drop(p);
    Py_END_ALLOW_THREADS
    if (!ok || clock_gettime(CLOCK_UPTIME_RAW,&now) || !peer_wait_ns(auth_end,now))
        Py_RETURN_FALSE;
#ifdef WB_RECEIVER
    pid_t pid;
    n = sizeof pid;
    if (!ok || getsockopt(fd,SOL_LOCAL,LOCAL_PEERPID,&pid,&n) || n!=sizeof pid || pid<=0)
        Py_RETURN_FALSE;
    return Py_BuildValue("(iy#)",pid,(const char *)&token,(Py_ssize_t)sizeof token);
#else
    return PyBool_FromLong(ok);
#endif
}
