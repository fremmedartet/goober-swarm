"""Single-threaded pre-exec launcher for restricted sandbox processes.

This helper is started as a fresh Python process so cgroup placement and rlimits
are configured without subprocess.Popen(preexec_fn), which is unsafe in a
multithreaded orchestrator.
"""
import os
from pathlib import Path
import resource
import sys

from seccomp_policy import create_seccomp_filter_fd, SeccompPolicyError


def prepare_and_exec(cgroup_path, cpu_seconds, file_size_bytes, address_space_bytes, argv):
    if not argv or not os.path.isabs(argv[0]):
        raise ValueError("sandbox command must use an absolute executable path")
    Path(cgroup_path, "cgroup.procs").write_text(str(os.getpid()))
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    resource.setrlimit(resource.RLIMIT_FSIZE, (file_size_bytes, file_size_bytes))
    resource.setrlimit(resource.RLIMIT_AS, (address_space_bytes, address_space_bytes))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
    filter_fd = create_seccomp_filter_fd()
    separator = argv.index("--") if "--" in argv else -1
    if separator < 0:
        os.close(filter_fd)
        raise ValueError("bubblewrap command separator is missing")
    argv[separator:separator] = ["--seccomp", str(filter_fd)]
    try:
        os.execv(argv[0], argv)
    finally:
        os.close(filter_fd)


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 5:
        raise SystemExit("usage: sandbox_launcher.py CGROUP CPU FILE_SIZE ADDRESS_SPACE -- COMMAND...")
    cgroup_path, cpu, file_size, address_space, separator, *command = args
    if separator != "--" or not command:
        raise SystemExit("invalid sandbox launcher arguments")
    try:
        prepare_and_exec(
            cgroup_path, int(cpu), int(file_size), int(address_space), command,
        )
    except (OSError, ValueError, SeccompPolicyError) as exc:
        print(f"sandbox launcher setup failed: {exc}", file=sys.stderr)
        raise SystemExit(125) from exc


if __name__ == "__main__":
    main()
