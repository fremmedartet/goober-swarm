"""Conservative libseccomp policy for untrusted sandbox workloads.

The filter defaults to allow for runtime compatibility and explicitly denies
kernel-management, namespace, tracing, cross-process, keyring, and io_uring
syscalls. clone3 returns ENOSYS so libc can fall back to clone.
"""
import ctypes
import ctypes.util
import errno
import os


class SeccompPolicyError(RuntimeError):
    """The host cannot compile the required seccomp policy."""


# These must resolve on the host ABI; without them the core boundary is incomplete.
REQUIRED_DENIED_SYSCALLS = (
    "mount", "umount2", "pivot_root", "chroot", "setns", "unshare",
    "ptrace", "bpf", "perf_event_open", "kexec_load", "init_module",
    "finit_module", "delete_module", "open_by_handle_at", "keyctl",
    "add_key", "request_key", "userfaultfd", "io_uring_setup",
    "io_uring_enter", "io_uring_register",
)
OPTIONAL_DENIED_SYSCALLS = (
    "kexec_file_load", "name_to_handle_at", "process_vm_writev",
    "process_vm_readv", "process_madvise", "reboot", "swapon",
    "swapoff", "acct", "quotactl", "syslog", "iopl", "ioperm",
    "modify_ldt", "vm86",
)


def _load_libseccomp():
    library = ctypes.util.find_library("seccomp")
    if not library:
        raise SeccompPolicyError("libseccomp is unavailable")
    try:
        lib = ctypes.CDLL(library, use_errno=True)
    except OSError as exc:
        raise SeccompPolicyError("Unable to load libseccomp") from exc

    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_release.argtypes = [ctypes.c_void_p]
    lib.seccomp_release.restype = None
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_syscall_resolve_name.restype = ctypes.c_int
    lib.seccomp_rule_add.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint,
    ]
    lib.seccomp_rule_add.restype = ctypes.c_int
    lib.seccomp_export_bpf.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.seccomp_export_bpf.restype = ctypes.c_int
    return lib


def create_seccomp_filter_fd():
    """Compile the deny policy into an inheritable memfd for bubblewrap --seccomp."""
    if not hasattr(os, "memfd_create"):
        raise SeccompPolicyError("memfd_create is required for seccomp filter handoff")
    lib = _load_libseccomp()
    # libseccomp action encoding: SCMP_ACT_ALLOW and SCMP_ACT_ERRNO(errno).
    action_allow = 0x7FFF0000
    action_errno = 0x00050000 | errno.EPERM
    action_enosys = 0x00050000 | errno.ENOSYS
    context = lib.seccomp_init(action_allow)
    if not context:
        raise SeccompPolicyError("libseccomp could not initialize a filter")
    fd = None
    try:
        for name in REQUIRED_DENIED_SYSCALLS:
            number = lib.seccomp_syscall_resolve_name(name.encode("ascii"))
            if number < 0:
                raise SeccompPolicyError("Required seccomp syscall is unavailable: " + name)
            result = lib.seccomp_rule_add(context, action_errno, number, 0)
            if result != 0:
                raise SeccompPolicyError("Unable to add seccomp rule: " + name)
        for name in OPTIONAL_DENIED_SYSCALLS:
            number = lib.seccomp_syscall_resolve_name(name.encode("ascii"))
            if number >= 0:
                result = lib.seccomp_rule_add(context, action_errno, number, 0)
                if result != 0:
                    raise SeccompPolicyError("Unable to add seccomp rule: " + name)
        clone3 = lib.seccomp_syscall_resolve_name(b"clone3")
        if clone3 >= 0:
            result = lib.seccomp_rule_add(context, action_enosys, clone3, 0)
            if result != 0:
                raise SeccompPolicyError("Unable to add clone3 compatibility rule")
        fd = os.memfd_create("goober-sandbox-seccomp", 0)
        if lib.seccomp_export_bpf(context, fd) != 0:
            raise SeccompPolicyError("libseccomp could not export the BPF program")
        if os.fstat(fd).st_size <= 0:
            raise SeccompPolicyError("libseccomp exported an empty BPF program")
        os.lseek(fd, 0, os.SEEK_SET)
        os.set_inheritable(fd, True)
        return fd
    except SeccompPolicyError:
        if fd is not None:
            os.close(fd)
        raise
    except OSError as exc:
        if fd is not None:
            os.close(fd)
        raise SeccompPolicyError("Unable to create the seccomp BPF handoff") from exc
    finally:
        lib.seccomp_release(context)
