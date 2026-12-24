"""Fail-closed single-thread Linux x86-64 worker bootstrap. Trusted code only before lock()."""
import ctypes as C
import errno
import json
import os
import resource
import sys


def require(value):
    if not value:
        raise RuntimeError("Linux x86-64 confinement unavailable")


def protect():
    require(sys.platform == "linux" and os.uname().machine == "x86_64" and C.sizeof(C.c_void_p) == 8)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    libc = C.CDLL(None, use_errno=True)
    require(libc.prctl(4, 0, 0, 0, 0) == 0)  # PR_SET_DUMPABLE
    require(libc.prctl(38, 1, 0, 0, 0) == 0)  # PR_SET_NO_NEW_PRIVS
    return libc


def lock():
    libc = protect()
    # Single-threaded CPython. No open, path mutation, process creation,
    # signals to peers, sockets, descriptor transfer, ptrace or io_uring.
    resource.setrlimit(resource.RLIMIT_CPU, (6, 7))
    resource.setrlimit(resource.RLIMIT_AS, (256 << 20, 256 << 20))
    resource.setrlimit(resource.RLIMIT_FSIZE, (4096, 4096))

    class Ins(C.Structure):
        _fields_ = [('code', C.c_ushort), ('jt', C.c_ubyte), ('jf', C.c_ubyte), ('k', C.c_uint)]

    class Program(C.Structure):
        _fields_ = [('len', C.c_ushort), ('filter', C.POINTER(Ins))]

    # seccomp_data.arch then seccomp_data.nr. Exact matches exclude x32.
    code = [Ins(32, 0, 0, 4), Ins(21, 1, 0, 0xc000003e), Ins(6, 0, 0, 0x80000000),
            Ins(32, 0, 0, 0)]
    # read, write, close, fstat, lseek, memory, signal state, getpid,
    # exit, fsync, getuid, futex, clock_gettime, exit_group, getrandom.
    for nr in (0, 1, 3, 5, 8, 9, 10, 11, 12, 13, 14, 15, 25, 28, 39, 60, 74, 102, 202, 228, 231, 318):
        code.extend([Ins(21, 0, 1, nr), Ins(6, 0, 0, 0x7fff0000)])
    code.append(Ins(6, 0, 0, 0x50000 | errno.EPERM))
    program = Program(len(code), (Ins * len(code))(*code))
    require(libc.prctl(22, 2, C.byref(program), 0, 0) == 0)
    try:
        os.open("/dev/null", os.O_RDONLY)
    except OSError as e:
        require(e.errno == errno.EPERM)
    else:
        raise RuntimeError("filter ineffective")


if __name__ == "__main__":
    # Inherit only explicit pipes and, for the writer, one write-only descriptor.
    # Read source through a dedicated pipe. Never use the broker's stdin for code.
    mode, number = sys.argv[1:]
    fd = int(number)
    if mode == "client":
        with os.fdopen(fd, "rb") as f:
            source = f.read(65537)
        require(len(source) <= 65536)
        lock()
        exec(compile(source.decode("utf-8"), "<client>", "exec"),
             {"__name__": "__main__", "sys": sys, "os": os, "json": json})
    elif mode == "write":
        lock()
        data = sys.stdin.buffer.read(4097)
        require(0 < len(data) <= 4096 and os.write(fd, data) == len(data))
        os.fsync(fd)
        os.close(fd)
        print(json.dumps(dict(path="result.txt", bytes_written=len(data), pid=os.getpid(),
                              isolated=bool(sys.flags.isolated))))
    else:
        raise ValueError("unknown worker")
