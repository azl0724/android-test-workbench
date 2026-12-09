/* CPython extension, linked inside the Workbench process, never a helper tool.
   No exported authorization token, session reuse, keychain item or auth log. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#import <Foundation/Foundation.h>
#import <LocalAuthentication/LocalAuthentication.h>
#import <ApplicationServices/ApplicationServices.h>
#import <SystemConfiguration/SystemConfiguration.h>
#import <Security/AuthSession.h>
#include <unistd.h>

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
typedef enum { WBIdentity, WBComponent, WBHelpers, WBResource, WBRunResource } Scope;
static PyObject *performScoped(PyObject *op,Scope scope) {
    @autoreleasepool {
        PyObject *m=PyImport_ImportModule(scope==WBRunResource?"workbench.run_resource":scope==WBResource?"workbench.resource_nomination":scope==WBHelpers?"workbench.recovery_helpers":
            scope==WBComponent?"workbench.component_commit":"workbench.attended_identity");
        if(!m)return NULL;
        PyObject *cls=PyObject_GetAttrString(m,scope==WBRunResource?"_RunChoice":scope==WBResource?"_Nomination":scope==WBHelpers?"_HelperAttempt":scope==WBComponent?"_Attempt":"_Prepared");Py_DECREF(m);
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
        NSString *reason=scope==WBRunResource?[NSString stringWithFormat:
            @"#7 / rev1：请对照您的独立设备登记。仅当 %@ 是本次指定手机时，确认将该传输绑定到当前排他租约中的 Clone App 正式会话。仅在既有助手及收尾保护均成立时继续；不解除隔离、不更改权限。",target]:scope==WBResource?[NSString stringWithFormat:
            @"#7 / rev1，Clone App：请对照您原有的私有设备登记。仅在 %@ 确为您本次指定的设备时确认。本次仅在当前恢复锁内选择一次已有传输；不查询手机、不启动应用、不解除隔离。",target]:scope==WBHelpers?[NSString stringWithFormat:
            @"设备 %@：仅在当前 Android 用户为 0 时，一次检查 io.appium.uiautomator2.server、io.appium.uiautomator2.server.test、io.appium.settings 三个精确进程名是否有 PID 信号。不确认任务归属，不启动、停止或清理，不解除隔离。",target]:scope==WBComponent?[NSString stringWithFormat:
            @"设备 %@：仅当 Android 当前用户为 0，查询 com.pengyou.cloneapp 的桌面启动组件一次。不会启动应用。提交后取消仅丢弃结果。",target]:[NSString stringWithFormat:
            @"仅当设备 %@ 的当前 Android 用户为 0，读取该用户 Clone App（com.pengyou.cloneapp）的名称、版本与桌面入口一次；不启动应用，不解除隔离。",target];
        LAContext *ctx=[LAContext new];ctx.touchIDAuthenticationAllowableReuseDuration=0;
        NSError *error=nil;
        if(![ctx canEvaluatePolicy:LAPolicyDeviceOwnerAuthentication error:&error])
            return fail("attended_policy_unavailable");
        dispatch_semaphore_t signal=dispatch_semaphore_create(0);
        __block BOOL approved=NO;
        if(!current(op))return NULL;
        [ctx evaluatePolicy:LAPolicyDeviceOwnerAuthentication localizedReason:reason
                      reply:^(BOOL ok,NSError *err){
            /* No socket, Python object or read capability is captured here.
               A callback delivered after cancellation cannot dispatch. */
            approved=ok && err==nil;dispatch_semaphore_signal(signal);
        }];
        @try {
            for (;;) {
                long pending;
                Py_BEGIN_ALLOW_THREADS
                pending=dispatch_semaphore_wait(signal,dispatch_time(DISPATCH_TIME_NOW,100*NSEC_PER_MSEC));
                Py_END_ALLOW_THREADS
                if(PyErr_CheckSignals()<0 || !current(op))return NULL;
                if(!consoleUser())return fail("attended_console_changed");
                if(!pending)break;
            }
            if(!approved)return fail("attended_not_authorized");
            if(!consoleUser())return fail("attended_console_changed");
            if(!current(op))return NULL;
            return PyObject_CallMethod(op,"_consume",NULL);
        } @finally { [ctx invalidate]; }
    }
}
static PyObject *perform(PyObject *self,PyObject *op){return performScoped(op,WBIdentity);}
static PyObject *performComponent(PyObject *self,PyObject *op){return performScoped(op,WBComponent);}
static PyObject *performHelpers(PyObject *self,PyObject *op){return performScoped(op,WBHelpers);}
static PyObject *performResource(PyObject *self,PyObject *op){return performScoped(op,WBResource);}
static PyObject *performRunResource(PyObject *self,PyObject *op){return performScoped(op,WBRunResource);}
static PyMethodDef methods[]={{"perform",perform,METH_O,NULL},{"perform_component",performComponent,METH_O,NULL},{"perform_helpers",performHelpers,METH_O,NULL},{"perform_resource",performResource,METH_O,NULL},{"perform_run_resource",performRunResource,METH_O,NULL},{"console_session",consoleSession,METH_NOARGS,NULL},{NULL,NULL,0,NULL}};
static struct PyModuleDef module={PyModuleDef_HEAD_INIT,"_mac_attended",NULL,-1,methods};
PyMODINIT_FUNC PyInit__mac_attended(void){ return PyModule_Create(&module); }
