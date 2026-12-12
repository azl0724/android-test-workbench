"""Isolated, single-PID proc_pidpath worker. No lock or service descriptors."""
import ctypes
import os
import sys


def main(pid):
    proc=ctypes.CDLL('/usr/lib/libproc.dylib').proc_pidpath
    proc.argtypes=[ctypes.c_int,ctypes.c_void_p,ctypes.c_uint32]
    proc.restype=ctypes.c_int
    buf=ctypes.create_string_buffer(4096)
    n=proc(pid,buf,len(buf))
    if not (0<n<len(buf) and len(buf.value)==n and buf.value.startswith(b'/')):
        return 1
    return 0 if os.write(1,buf.value)==n else 1


if __name__=='__main__':
    sys.exit(main(int(sys.argv[1])))
