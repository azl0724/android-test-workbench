/* CPython extension, linked inside the Workbench process, never a helper tool.
   No exported authorization token, session reuse, keychain item or auth log. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#import <Foundation/Foundation.h>
#import <LocalAuthentication/LocalAuthentication.h>
#import <ApplicationServices/ApplicationServices.h>
#import <SystemConfiguration/SystemConfiguration.h>
#import <Security/AuthSession.h>
#import <Security/Security.h>
#include <unistd.h>
#include <time.h>
#include "sealed_listener.h"

// Microseconds relative to the start of this native policy check. -1 = unseen.
typedef struct { long long count, total, max; } Times;
typedef struct { long long at, ok, domain, code; } Reply;
static long long micros(void) { return clock_gettime_nsec_np(CLOCK_MONOTONIC)/1000; }
static void addTime(Times *t,long long elapsed) {
    t->count++; t->total+=elapsed; if(elapsed>t->max)t->max=elapsed;
}
static long long errorKind(NSError *error) {
    if(!error)return 0;
    if([error.domain isEqualToString:LAErrorDomain])return 1;
    if([error.domain isEqualToString:NSOSStatusErrorDomain])return 2;
    return 3; // Unknown domain: never serialize localized strings or userInfo.
}
@interface WBPolicyReply : NSObject {
    @public Reply value;
}
@end
@implementation WBPolicyReply
@end

static void (^replyRecorder(WBPolicyReply *state, dispatch_semaphore_t signal,
                           long long origin))(BOOL,NSError *) {
    return ^(BOOL ok,NSError *err){
        @synchronized(state) {
            if(state->value.at<0)state->value=(Reply){micros()-origin,ok,errorKind(err),err.code};
        }
        dispatch_semaphore_signal(signal);
    };
}
static void snapshot(PyObject *op, long long canIn, long long canOut, NSError *error,
                     long long call, long long returned, Reply reply, Times wait, Times guard,
                     long long signalled) {
    PyObject *type,*value,*tb;
    PyErr_Fetch(&type,&value,&tb);
    PyObject *data=Py_BuildValue("{s:L,s:L,s:L,s:L,s:L,s:L,s:L,s:L,s:L,s:L,s:L,s:L,s:L,s:L,s:L,s:L,s:L,s:L}",
        "can_enter",canIn,"can_return",canOut,"can_domain",errorKind(error),"can_code",(long long)error.code,
        "evaluate_call",call,"evaluate_return",returned,"reply_seen",(long long)(reply.at>=0),
        "reply_at",reply.at,"ok",reply.ok,"reply_domain",reply.domain,"reply_code",reply.code,
        "wait_count",wait.count,"wait_total",wait.total,"wait_max",wait.max,
        "guard_count",guard.count,"guard_total",guard.total,"guard_max",guard.max,"signalled",signalled);
    if(data){PyObject_SetAttrString(op,"native_snapshot",data);Py_DECREF(data);}
    PyErr_Clear();
    PyErr_Restore(type,value,tb);
}

static BOOL consoleUser(void) {
    uid_t uid=(uid_t)-1; gid_t gid;
    CFStringRef user=SCDynamicStoreCopyConsoleUser(NULL,&uid,&gid);
    BOOL ok=user && uid==getuid(); if(user) CFRelease(user);
    NSDictionary *d=CFBridgingRelease(CGSessionCopyCurrentDictionary());
    return ok && [d[(__bridge NSString*)kCGSessionOnConsoleKey] boolValue]
              && [d[(__bridge NSString*)kCGSessionLoginDoneKey] boolValue];
}
static PyObject *fail(const char *msg) { PyErr_SetString(PyExc_ValueError,msg);return NULL; }
static PyObject *consoleSession(PyObject *self,PyObject *unused) {
    @autoreleasepool {
        NSDictionary *d=CFBridgingRelease(CGSessionCopyCurrentDictionary());
        SecuritySessionId sid=0;
        if(SessionGetInfo(callerSecuritySession,&sid,NULL)!=errSessionSuccess || !consoleUser() ||
           ![d[(__bridge NSString*)kCGSessionOnConsoleKey] boolValue] ||
           ![d[(__bridge NSString*)kCGSessionLoginDoneKey] boolValue])
            return fail("attended_console_unavailable");
        return PyLong_FromUnsignedLongLong(sid);
    }
}
static BOOL current(PyObject *op) {
    PyObject *r=PyObject_CallMethod(op,"pending",NULL);
    if(!r)return NO; Py_DECREF(r);return YES;
}
typedef enum { WBIdentity, WBComponent, WBHelpers, WBResource, WBRunResource, WBInstallRead } Scope;
static PyObject *performScoped(PyObject *op,Scope scope) {
    @autoreleasepool {
        PyObject *m=PyImport_ImportModule(scope==WBInstallRead?"workbench.helper_install_read":
            scope==WBRunResource?"workbench.run_resource":scope==WBResource?"workbench.resource_nomination":scope==WBHelpers?"workbench.recovery_helpers":
            scope==WBComponent?"workbench.component_commit":"workbench.attended_identity");
        if(!m)return NULL;
        PyObject *cls=PyObject_GetAttrString(m,scope==WBInstallRead?"_InstallRead":
            scope==WBRunResource?"_RunChoice":scope==WBResource?"_Nomination":scope==WBHelpers?"_HelperAttempt":scope==WBComponent?"_Attempt":"_Prepared");Py_DECREF(m);
        if(!cls)return NULL;
        BOOL exact=((PyObject*)Py_TYPE(op)==cls);Py_DECREF(cls);
        if(!exact)return fail("attended_operation_invalid");
        if(!current(op))return NULL;
        if(!consoleUser())return fail("attended_console_unavailable");
        PyObject *v=PyObject_GetAttrString(op,"serial");
        if(!v)return NULL;
        const char *s=PyUnicode_AsUTF8(v);
        NSString *target=s?[NSString stringWithUTF8String:s]:nil;Py_DECREF(v);
        if(!target)return NULL;
        NSString *reason=scope==WBInstallRead?[NSString stringWithFormat:
            @"请核对原设备 %@：仅一次只读核对用户 0 的 Appium server、server.test、Settings 和 Workbench Observer 安装状态、UID 和 APK 摘要。无安装、启动、清理或解除隔离。",target]:scope==WBRunResource?[NSString stringWithFormat:
            @"#7 / rev1：请对照您的独立设备登记。仅当 %@ 是本次指定手机时，确认将该传输绑定到当前排他租约中的 Clone App 正式会话。仅在既有助手及收尾保护均成立时继续；不解除隔离、不更改权限。",target]:scope==WBResource?[NSString stringWithFormat:
            @"#7 / rev1，Clone App：请对照您原有的私有设备登记。仅在 %@ 确为您本次指定的设备时确认。本次仅在当前恢复锁内选择一次已有传输；不查询手机、不启动应用、不解除隔离。",target]:scope==WBHelpers?[NSString stringWithFormat:
            @"设备 %@：仅在当前 Android 用户为 0 时，一次检查 io.appium.uiautomator2.server、io.appium.uiautomator2.server.test、io.appium.settings 三个精确进程名是否有 PID 信号。不确认任务归属，不启动、停止或清理，不解除隔离。",target]:scope==WBComponent?[NSString stringWithFormat:
            @"设备 %@：仅当 Android 当前用户为 0，查询 com.pengyou.cloneapp 的桌面启动组件一次。不会启动应用。提交后取消仅丢弃结果。",target]:[NSString stringWithFormat:
            @"仅当设备 %@ 的当前 Android 用户为 0，读取该用户 Clone App（com.pengyou.cloneapp）的名称、版本与桌面入口一次；不启动应用，不解除隔离。",target];
        LAContext *ctx=[LAContext new];ctx.touchIDAuthenticationAllowableReuseDuration=0;
        NSError *error=nil;
        const long long origin=micros();
        long long canIn=micros()-origin,canOut=-1,call=-1,returned=-1,signalled=0;
        Times wait={0},guard={0};
        WBPolicyReply *state=[WBPolicyReply new];
        state->value=(Reply){-1,-1,0,0};
        @try {
            BOOL available=[ctx canEvaluatePolicy:LAPolicyDeviceOwnerAuthentication error:&error];
            canOut=micros()-origin;
            if(!available)return fail("attended_policy_unavailable");
            dispatch_semaphore_t signal=dispatch_semaphore_create(0);
            if(!current(op))return NULL;
            call=micros()-origin;
            [ctx evaluatePolicy:LAPolicyDeviceOwnerAuthentication localizedReason:reason
                          reply:replyRecorder(state,signal,origin)];
            returned=micros()-origin;
            for (;;) {
                long pending;
                Py_BEGIN_ALLOW_THREADS
                long long before=micros();
                pending=dispatch_semaphore_wait(signal,dispatch_time(DISPATCH_TIME_NOW,100*NSEC_PER_MSEC));
                addTime(&wait,micros()-before);
                Py_END_ALLOW_THREADS
                if(!pending)signalled=1;
                long long checking=micros();
                BOOL valid=PyErr_CheckSignals()>=0 && current(op);
                BOOL onConsole=valid && consoleUser();
                addTime(&guard,micros()-checking);
                if(!valid)return NULL;
                if(!onConsole)return fail("attended_console_changed");
                if(!pending)break;
            }
            @synchronized(state) {
                if(state->value.ok!=1 || state->value.domain!=0)return fail("attended_not_authorized");
            }
            if(scope==WBComponent || scope==WBInstallRead) {
                PyObject *mark=PyObject_CallMethod(op,"_final_guard",NULL);
                if(!mark)return NULL;
                Py_DECREF(mark);
            }
            if(!consoleUser())return fail("attended_console_changed");
            if(!current(op))return NULL;
            return PyObject_CallMethod(op,"_consume",NULL);
        } @finally {
            if(scope==WBComponent || scope==WBInstallRead) {
                Reply observed;
                @synchronized(state) { observed=state->value; }
                snapshot(op,canIn,canOut,error,call,returned,observed,wait,guard,signalled);
            }
            [ctx invalidate];
        }
    }
}
static PyObject *perform(PyObject *self,PyObject *op){return performScoped(op,WBIdentity);}
static PyObject *performComponent(PyObject *self,PyObject *op){return performScoped(op,WBComponent);}
static PyObject *performHelpers(PyObject *self,PyObject *op){return performScoped(op,WBHelpers);}
#ifdef WB_FIRST_SESSION
static PyObject *performInstallRead(PyObject *self,PyObject *op){return performScoped(op,WBInstallRead);}
#endif
static PyObject *performResource(PyObject *self,PyObject *op){return performScoped(op,WBResource);}
static PyObject *performRunResource(PyObject *self,PyObject *op){return performScoped(op,WBRunResource);}
// One transient P-256 key per bootstrapped channel. Never consult a
// keychain, export the private scalar, or provide a signing operation.
typedef struct { SecKeyRef key; } CarrierKey;
static void disposeCarrier(PyObject *cap) {
    CarrierKey *p=PyCapsule_GetPointer(cap,"WB.channel");
    if (p) { if (p->key) CFRelease(p->key); free(p); }
}
static PyObject *channelKey(PyObject *self,PyObject *unused) {
    @autoreleasepool {
        NSDictionary *attributes=@{(__bridge id)kSecAttrKeyType:(__bridge id)kSecAttrKeyTypeECSECPrimeRandom,
            (__bridge id)kSecAttrKeySizeInBits:@256,(__bridge id)kSecAttrIsPermanent:@NO};
        CarrierKey *p=calloc(1,sizeof *p);
        if (!p) return PyErr_NoMemory();
        p->key=SecKeyCreateRandomKey((__bridge CFDictionaryRef)attributes,NULL);
        if (!p->key) { free(p); return fail("carrier_ephemeral"); }
        PyObject *cap=PyCapsule_New(p,"WB.channel",disposeCarrier);
        if (!cap) { CFRelease(p->key); free(p); return NULL; }
        SecKeyRef pub=SecKeyCopyPublicKey(p->key);
        NSData *data=pub?CFBridgingRelease(SecKeyCopyExternalRepresentation(pub,NULL)):nil;
        if (pub) CFRelease(pub);
        if (data.length!=65) { Py_DECREF(cap); return fail("carrier_public"); }
        return Py_BuildValue("Ny#",cap,(const char *)data.bytes,(Py_ssize_t)data.length);
    }
}
static PyObject *channelDerive(PyObject *self,PyObject *args) {
    PyObject *cap;
    const char *bytes;
    Py_ssize_t len;
    if (!PyArg_ParseTuple(args,"Oy#",&cap,&bytes,&len)) return NULL;
    CarrierKey *p=PyCapsule_GetPointer(cap,"WB.channel");
    if (!p) return NULL;
    SecKeyRef local=p->key;
    if (!local) return fail("carrier_spent");
    p->key=NULL;
    @autoreleasepool {
        NSDictionary *attrs=@{(__bridge id)kSecAttrKeyType:(__bridge id)kSecAttrKeyTypeECSECPrimeRandom,
            (__bridge id)kSecAttrKeyClass:(__bridge id)kSecAttrKeyClassPublic,
            (__bridge id)kSecAttrKeySizeInBits:@256};
        SecKeyRef peer=len==65 && bytes[0]==4 ? SecKeyCreateWithData(
            (__bridge CFDataRef)[NSData dataWithBytes:bytes length:65],(__bridge CFDictionaryRef)attrs,NULL):NULL;
        NSData *shared=peer?CFBridgingRelease(SecKeyCopyKeyExchangeResult(local,
            kSecKeyAlgorithmECDHKeyExchangeStandard,peer,(__bridge CFDictionaryRef)@{},NULL)):nil;
        if (peer) CFRelease(peer);
        CFRelease(local);
        if (shared.length!=32) return fail("carrier_point");
        return PyBytes_FromStringAndSize(shared.bytes,32);
    }
}
#ifdef WB_FIRST_SESSION
#include <libproc.h>
#include "local_first_keys.h"
/* No path, key selector or arbitrary data signing API. Only the two Android
 * observer records can be encoded by this isolated, explicit build. */
static PyObject *firstIssue(PyObject *unused, PyObject *args) {
    const char *point,*hashes,*channel;
    Py_ssize_t n,m,k;
    unsigned long long ttl;
    if (!PyArg_ParseTuple(args,"y#y#y#K",&point,&n,&hashes,&m,&channel,&k,&ttl)) return NULL;
    if (n!=65 || point[0]!=4 || m!=64 || !((k==0 && !ttl) ||
        (k==32 && ttl && ttl<=60000000000ULL))) goto fail;
    @autoreleasepool {
        char path[PROC_PIDPATHINFO_MAXSIZE];
        if(proc_pidpath(getpid(),path,sizeof path)<=0) goto fail;
        char *tail=strrchr(path,'/');
        if(!tail || strcmp(tail,"/workbench-host")) goto fail;
        *tail=0;
        int parent=wb_private_dir(AT_FDCWD,path);
        if(parent<0) goto fail;
        int dir=wb_private_dir(parent,"local-first-keys");
        close(parent);
        if(dir<0) goto fail;
        SecKeyRef key=wb_open_key(dir,"issuer",[NSData dataWithBytes:point length:n]);
        close(dir);
        if(!key) goto fail;
        NSMutableData *message=[NSMutableData data];
        if(k){
            uint64_t remaining=CFSwapInt64HostToBig(ttl);
            [message appendBytes:"WBLA1" length:5];
            [message appendBytes:channel length:32];
            [message appendBytes:hashes length:64];
            [message appendBytes:&remaining length:8];
        } else {
            NSMutableString *ack=[NSMutableString stringWithString:@"[\"workbench.custody-ack/1\",\"redeem\",\""];
            for(int i=0;i<64;i++){
                if(i==32) [ack appendString:@"\",\""];
                [ack appendFormat:@"%02x",(unsigned char)hashes[i]];
            }
            [ack appendString:@"\"]"];
            [message appendData:[ack dataUsingEncoding:NSASCIIStringEncoding]];
        }
        NSData *proof=CFBridgingRelease(SecKeyCreateSignature(key,
            kSecKeyAlgorithmECDSASignatureMessageX962SHA256,(__bridge CFDataRef)message,NULL));
        CFRelease(key);
        if(proof) return PyBytes_FromStringAndSize(proof.bytes,proof.length);
    }
fail:
    PyErr_SetString(PyExc_ValueError,"first_site_issuer_unavailable");
    return NULL;
}
#endif
static PyMethodDef methods[]={
#ifdef WB_FIRST_SESSION
    {"_first_issue",firstIssue,METH_VARARGS,NULL},
#endif
    {"_channel_key",channelKey,METH_NOARGS,NULL},
    {"_channel_derive",channelDerive,METH_VARARGS,NULL},
    {"sealed_queue",sealedQueue,METH_VARARGS,NULL},
    {"sealed_peer",sealedPeer,METH_VARARGS,NULL},
    {"perform",perform,METH_O,NULL},{"perform_component",performComponent,METH_O,NULL},
    {"perform_helpers",performHelpers,METH_O,NULL},{"perform_resource",performResource,METH_O,NULL},
#ifdef WB_FIRST_SESSION
    {"perform_install_read",performInstallRead,METH_O,NULL},
#endif
    {"perform_run_resource",performRunResource,METH_O,NULL},{"console_session",consoleSession,METH_NOARGS,NULL},
    {NULL,NULL,0,NULL}};
static struct PyModuleDef module={PyModuleDef_HEAD_INIT,"_mac_attended",NULL,-1,methods};
PyMODINIT_FUNC PyInit__mac_attended(void){ return PyModule_Create(&module); }
