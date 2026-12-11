/* Only predicates leave the process. Never return opaque kernel handles. */
#include <sys/socket.h>
#include <libproc.h>

static int local_stream(pid_t pid, int fd, struct socket_fdinfo *out) {
    return fd >= 0 && proc_pidfdinfo(pid,fd,PROC_PIDFDSOCKETINFO,out,sizeof(*out)) == sizeof(*out)
        && out->psi.soi_kind == SOCKINFO_UN && out->psi.soi_family == AF_UNIX
        && out->psi.soi_type == SOCK_STREAM && out->psi.soi_so != 0;
}

static PyObject *sealedQueue(PyObject *self, PyObject *args) {
    int fd, expected;
    struct socket_fdinfo info;
    if (!PyArg_ParseTuple(args,"ii",&fd,&expected)) return NULL;
    return PyBool_FromLong(expected>0 && expected<=32 && local_stream(getpid(),fd,&info)
        && (info.psi.soi_options & SO_ACCEPTCONN) && info.psi.soi_incqlen==0
        && info.psi.soi_qlen==expected);
}

static PyObject *sealedPeer(PyObject *self, PyObject *args) {
    int fd, pid;
    if (!PyArg_ParseTuple(args,"ii",&fd,&pid)) return NULL;
    struct socket_fdinfo source, candidate;
    if (pid<=1 || pid==getpid() || !local_stream(getpid(),fd,&source)
        || !source.psi.soi_proto.pri_un.unsi_conn_so) Py_RETURN_FALSE;
    struct proc_fdinfo entries[512];
    int n=proc_pidinfo(pid,PROC_PIDLISTFDS,0,entries,sizeof(entries));
    if (n<=0 || n>=sizeof(entries) || n%sizeof(entries[0])) Py_RETURN_FALSE;
    int matched=0;
    for (size_t i=0; i<n/sizeof(entries[0]); i++) {
        if (entries[i].proc_fdtype!=PROX_FDTYPE_SOCKET ||
            !local_stream(pid,entries[i].proc_fd,&candidate)) continue;
        if (source.psi.soi_proto.pri_un.unsi_conn_so==candidate.psi.soi_so &&
            candidate.psi.soi_proto.pri_un.unsi_conn_so==source.psi.soi_so) matched++;
    }
    return PyBool_FromLong(matched==1);
}
