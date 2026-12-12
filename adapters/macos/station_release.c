/* Detached, public release material, never a signer or resource issuer.
 * No arguments, inherited FD, environment, CWD or caller-selected path. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <mach-o/dyld.h>
#include <sys/stat.h>
#include <fcntl.h>
#include <unistd.h>
#include <limits.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>

static PyObject *invalid(void) {
    PyErr_SetString(PyExc_ValueError,"station_release_envelope_invalid");
    return NULL;
}

static PyObject *approval(PyObject *self, PyObject *unused) {
    char raw[PATH_MAX], path[PATH_MAX];
    uint32_t size=sizeof raw;
    if (_NSGetExecutablePath(raw,&size) || !realpath(raw,path)) return invalid();
    char *last=strrchr(path,'/');
    if (!last || last==path) return invalid();
    *last=0;
    int dir=open(path,O_DIRECTORY|O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
    if (dir<0) return invalid();
    int fd=openat(dir,"station-release.v1",O_RDONLY|O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC);
    int error=errno;
    close(dir);
    if (fd<0) {
        if (error!=ENOENT) return invalid();
        PyErr_SetString(PyExc_FileNotFoundError,"station_release_envelope_missing");
        return NULL;
    }
    unsigned char buf[8192+1024+140];
    struct stat st;
    if (fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_nlink!=1 ||
        (st.st_mode&0022) || st.st_size<140 || st.st_size>(off_t)sizeof buf) {
        close(fd);
        return invalid();
    }
    size_t used=0, total=(size_t)st.st_size;
    while (used<total) {
        ssize_t n=read(fd,buf+used,total-used);
        if (n<0 && errno==EINTR) continue;
        if (n<=0) break;
        used+=(size_t)n;
    }
    unsigned char extra;
    int complete=(used==total && read(fd,&extra,1)==0);
    close(fd);
    if (!complete || memcmp(buf,"WBREL001",8)) return invalid();
    unsigned int k=buf[8]*256u+buf[9], s=buf[10]*256u+buf[11];
    if (!k || k>8192 || !s || s>1024 || total!=140+k+s) return invalid();
    for (size_t i=12;i<140;i++)
        if (!((buf[i]>='0' && buf[i]<='9') || (buf[i]>='a' && buf[i]<='f'))) return invalid();
    return Py_BuildValue("(y#s#s#y#)",buf+140,(Py_ssize_t)k,buf+12,(Py_ssize_t)64,
                         buf+76,(Py_ssize_t)64,buf+140+k,(Py_ssize_t)s);
}

static PyMethodDef methods[]={{"approval",approval,METH_NOARGS,NULL},{NULL,NULL,0,NULL}};
static struct PyModuleDef module={PyModuleDef_HEAD_INIT,"_workbench_release_v1",NULL,-1,methods};
PyMODINIT_FUNC PyInit__workbench_release_v1(void) { return PyModule_Create(&module); }
