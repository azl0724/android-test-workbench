"""Exercise native callback storage, not authentication. No LAContext or ADB."""
import json
from pathlib import Path
import subprocess
import sys
import sysconfig
import tempfile
import unittest

from workbench.component_journal import _Trace, _valid_trace


_SOURCE = r"""
#include "mac_attended.m"
static PyObject *sample(PyObject *self,PyObject *args) {
    PyObject *op;
    int scenario;
    if(!PyArg_ParseTuple(args,"Oi",&op,&scenario))return NULL;
    @autoreleasepool {
        WBPolicyReply *state=[WBPolicyReply new];
        state->value=(Reply){-1,-1,0,0};
        dispatch_semaphore_t signal=dispatch_semaphore_create(0);
        long long t=micros();
        void (^callback)(BOOL,NSError*)=replyRecorder(state,signal,t);
        NSError *err=[NSError errorWithDomain:LAErrorDomain code:-2
                          userInfo:@{NSLocalizedDescriptionKey:@"private sentinel"}];
        if(scenario!=0)dispatch_async(dispatch_get_global_queue(0,0),^{
            callback(scenario==1,scenario==1?nil:err);
        });
        Times wait={0},guard={0};
        long status=dispatch_semaphore_wait(signal,dispatch_time(DISPATCH_TIME_NOW,
                                scenario==0?1000000:1000000000));
        addTime(&wait,micros()-t);
        Reply copy;
        @synchronized(state){copy=state->value;}
        if(scenario==0)callback(NO,err); // cleanup after frozen observation
        if(scenario==2)PyErr_SetString(PyExc_TimeoutError,"guard timeout");
        snapshot(op,0,0,nil,0,0,copy,wait,guard,!status);
        if(PyErr_Occurred())return NULL;
        Py_RETURN_NONE;
    }
}
static PyMethodDef samples[]={{"sample",sample,METH_VARARGS,NULL},{NULL}};
static struct PyModuleDef testmodule={PyModuleDef_HEAD_INIT,"scalar_test",NULL,-1,samples};
PyMODINIT_FUNC PyInit_scalar_test(void){return PyModule_Create(&testmodule);}
"""


@unittest.skipUnless(sys.platform=='darwin','Darwin scalar recorder')
class AttendedScalars(unittest.TestCase):
    def test_native_snapshot_before_cleanup_and_after_signal(self):
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory)/'sample.m'
            source.write_text(_SOURCE)
            target=source.with_name('scalar_test'+sysconfig.get_config_var('EXT_SUFFIX'))
            cmd=['/usr/bin/xcrun','clang','-bundle','-undefined','dynamic_lookup','-fobjc-arc',
                 '-I'+sysconfig.get_path('include'),'-I'+str(Path(__file__).resolve().parents[1]/'adapters/macos'),
                 str(source),'-o',str(target)]
            for framework in ('Foundation','LocalAuthentication','ApplicationServices','SystemConfiguration','Security'):
                cmd.extend(['-framework',framework])
            subprocess.run(cmd,check=True,timeout=60)
            rows=subprocess.check_output([sys.executable,'-I','-c',"""
import json,sys,types
sys.path.insert(0,sys.argv[1])
import scalar_test
for i in range(3):
    op=types.SimpleNamespace()
    try:scalar_test.sample(op,i)
    except TimeoutError as exc:
        assert i==2 and str(exc)=='guard timeout'
    else:assert i!=2
    print(json.dumps(op.native_snapshot))
""",directory],timeout=10)
        self.assertNotIn(b'private sentinel',rows)
        absent,ok,error=map(json.loads,rows.splitlines())
        for row in (absent,ok,error):
            trace=_Trace()
            trace.native=row
            self.assertTrue(_valid_trace(trace.snapshot(),True))
            self.assertEqual(row['wait_count'],1)
            self.assertEqual(row['wait_total'],row['wait_max'])
        self.assertEqual((absent['reply_seen'],absent['reply_at'],absent['signalled']),(0,-1,0))
        self.assertEqual((ok['reply_seen'],ok['ok'],ok['signalled']),(1,1,1))
        self.assertEqual((error['reply_domain'],error['reply_code'],error['ok'],error['signalled']),(1,-2,0,1))
