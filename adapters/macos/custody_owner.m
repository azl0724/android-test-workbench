/* Dedicated owner, no runtime arguments, key import, UI or enrollment. */
#define PY_SSIZE_T_CLEAN
#include "custody_service.h"
#include "custody_frozen.h"
#import <Foundation/Foundation.h>
#import <LocalAuthentication/LocalAuthentication.h>
#import <Security/Security.h>
#include <math.h>
#include <unistd.h>
#include <libproc.h>

#define WB_ALGORITHM kSecKeyAlgorithmECDSASignatureMessageX962SHA256

static PyObject *unavailable(void) {
    PyErr_SetString(PyExc_ValueError,"custody_owner_key_unavailable");
    return NULL;
}

static void dispose(PyObject *capsule) {
    CFRelease(PyCapsule_GetPointer(capsule,"custody.owner"));
}

static double monotonic(void) {
    struct timespec now;
    if (clock_gettime(CLOCK_UPTIME_RAW,&now)) return INFINITY;
    return now.tv_sec + now.tv_nsec / 1e9;
}

static PyObject *attest(PyObject *capsule, PyObject *args) {
    SecKeyRef key = (SecKeyRef)PyCapsule_GetPointer(capsule,"custody.owner");
    const char *data;
    Py_ssize_t n;
    double end;
    if (!key || !PyArg_ParseTuple(args,"y#d",&data,&n,&end)) return NULL;
    if (n<=0 || n>16384 || !isfinite(end) || monotonic()>=end) return unavailable();
    @autoreleasepool {
        NSData *message = [NSData dataWithBytes:data length:n];
        CFDataRef result = NULL;
        Py_BEGIN_ALLOW_THREADS
        if (monotonic()<end)
            result = SecKeyCreateSignature(key,WB_ALGORITHM,(__bridge CFDataRef)message,NULL);
        Py_END_ALLOW_THREADS
        NSData *signature = CFBridgingRelease(result);
        if (!signature || monotonic()>=end) return unavailable();
        return PyBytes_FromStringAndSize(signature.bytes,signature.length);
    }
}

/* Only the frozen, release-checked issuer receives this function. Match a
 * single existing hardware identity. Compare the public point, not a label.
 * The opaque private key reference stays in the native process. */
static PyObject *lookup(PyObject *unused, PyObject *args) {
    const char *tag,*point;
    Py_ssize_t n,m;
    if (!PyArg_ParseTuple(args,"y#y#",&tag,&n,&point,&m)) return NULL;
    if (n<1 || n>128 || m!=65 || point[0]!=4) return unavailable();
    LAContext *context = [LAContext new];
    context.interactionNotAllowed = YES;
    NSDictionary *query = @{
        (__bridge id)kSecClass:(__bridge id)kSecClassKey,
        (__bridge id)kSecAttrKeyClass:(__bridge id)kSecAttrKeyClassPrivate,
        (__bridge id)kSecAttrKeyType:(__bridge id)kSecAttrKeyTypeECSECPrimeRandom,
        (__bridge id)kSecAttrTokenID:(__bridge id)kSecAttrTokenIDSecureEnclave,
        (__bridge id)kSecAttrApplicationTag:[NSData dataWithBytes:tag length:n],
        (__bridge id)kSecUseAuthenticationContext:context,
        (__bridge id)kSecUseDataProtectionKeychain:@YES,
        (__bridge id)kSecReturnRef:@YES,
        (__bridge id)kSecMatchLimit:(__bridge id)kSecMatchLimitOne
    };
    CFTypeRef ref = NULL;
    if (SecItemCopyMatching((__bridge CFDictionaryRef)query,&ref)!=errSecSuccess || !ref)
        return unavailable();
    SecKeyRef key = (SecKeyRef)ref;
    SecKeyRef pub = SecKeyCopyPublicKey(key);
    NSData *bytes = pub ? CFBridgingRelease(SecKeyCopyExternalRepresentation(pub,NULL)) : nil;
    if (pub) CFRelease(pub);
    if (![bytes isEqualToData:[NSData dataWithBytes:point length:m]] ||
        !SecKeyIsAlgorithmSupported(key,kSecKeyOperationTypeSign,WB_ALGORITHM)) {
        CFRelease(key);
        return unavailable();
    }
    PyObject *handle = PyCapsule_New((void *)key,"custody.owner",dispose);
    if (!handle) { CFRelease(key); return NULL; }
    static PyMethodDef method = {"attest",attest,METH_VARARGS,NULL};
    PyObject *fn = PyCFunction_New(&method,handle);
    Py_DECREF(handle);
    return fn;
}

int main(int argc,char **argv) {
    if (argc!=1 || WBRegisterCustodyService()) return 2;
    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.site_import = config.write_bytecode = 0;
    config.use_frozen_modules = config.module_search_paths_set = 1;
    char path[PROC_PIDPATHINFO_MAXSIZE];
    if (proc_pidpath(getpid(), path, sizeof path) <= 0 ||
        PyStatus_Exception(PyConfig_SetBytesString(&config, &config.executable, path))) return 2;
    if (PyStatus_Exception(PyWideStringList_Append(&config.module_search_paths,WB_STDLIB))
        || PyStatus_Exception(PyWideStringList_Append(&config.module_search_paths,WB_DYNLOAD))
        || PyStatus_Exception(Py_InitializeFromConfig(&config))) return 2;
    PyConfig_Clear(&config);
    @autoreleasepool {
        static PyMethodDef method = {"lookup",lookup,METH_VARARGS,NULL};
        PyObject *hardware = PyCFunction_New(&method,NULL);
        if (!hardware) return 2;
        PyObject *result = WBRunProductOwner(hardware,monotonic()+90.0);
        Py_DECREF(hardware);
        if (result!=Py_True) {
            PyObject *error = PyErr_GetRaisedException();
            PyObject *msg = error ? PyObject_Str(error) : NULL;
            const char *reason = "custody_owner_unconfirmed";
            const char *allowed[] = {"custody_service_not_enrolled","custody_owner_not_approved",
                                     "custody_owner_key_unavailable","custody_owner_listener",NULL};
            for (int i=0;msg && allowed[i];i++)
                if (!PyUnicode_CompareWithASCIIString(msg,allowed[i])) reason=allowed[i];
            fprintf(stderr,"%s\n",reason);
            /* An unconfirmed drain may still own a blocking call. */
            _exit(2);
        }
        Py_DECREF(result);
    }
    return Py_FinalizeEx()<0 ? 2 : 0;
}
