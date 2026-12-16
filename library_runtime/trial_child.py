"""Filesystem-free Python calculations with preloaded stdlib and a syscall allowlist."""
import ctypes
import errno
import io
import itertools
import json
import math
import random
import resource
import statistics
import sys


def main():
    source = sys.stdin.read()
    resource.setrlimit(resource.RLIMIT_CPU, (12, 12))
    resource.setrlimit(resource.RLIMIT_AS, (256 << 20, 256 << 20))
    sec = ctypes.CDLL("libseccomp.so.2")
    sec.seccomp_init.restype = ctypes.c_void_p
    ctx = ctypes.c_void_p(sec.seccomp_init(0x00050000 | errno.EPERM))
    if not ctx.value:
        raise RuntimeError("Could not prepare isolation")
    for name in ("read write close fstat lseek brk mmap mprotect munmap mremap madvise futex "
                 "getrandom clock_gettime gettimeofday rt_sigaction rt_sigreturn rt_sigprocmask "
                 "getpid gettid sigaltstack exit exit_group").split():
        number = sec.seccomp_syscall_resolve_name(name.encode())
        if number < 0 or sec.seccomp_rule_add(ctx, 0x7fff0000, number, 0):
            raise RuntimeError("Could not allow " + name)
    if sec.seccomp_load(ctx):
        raise RuntimeError("Cannot install seccomp. Trial did not run.")
    exec(source, {"__name__": "__main__"})


if __name__ == "__main__":
    main()
