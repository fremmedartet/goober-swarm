"""Fail-closed, network-isolated command execution for benchmark fixtures.

Requires a caller-provisioned minimal root filesystem and bubblewrap. This module never
downloads runtimes, injects credentials, enables networking, or invokes a shell.
"""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from sandbox_cgroup import SandboxCgroup, SandboxCgroupError

MAX_TIMEOUT_SECONDS = 60
MAX_OUTPUT_BYTES = 256 * 1024
MAX_TMPFS_BYTES = 256 * 1024 * 1024
MAX_WORKSPACE_TMPFS_BYTES = 64 * 1024 * 1024
DEFAULT_MEMORY_LIMIT_BYTES = 2 * 1024 * 1024 * 1024
MAX_MEMORY_LIMIT_BYTES = 8 * 1024 * 1024 * 1024
MAX_CONCURRENT_SANDBOXES = 1
_SANDBOX_SLOT = threading.BoundedSemaphore(MAX_CONCURRENT_SANDBOXES)


class SandboxUnavailable(RuntimeError):
    """The host cannot provide the required isolation boundary."""


class RestrictedExecutor:
    def __init__(self, rootfs, *, timeout_seconds=30, output_limit=MAX_OUTPUT_BYTES,
                 memory_limit_bytes=DEFAULT_MEMORY_LIMIT_BYTES, allowed_executables=None):
        raw_root = Path(rootfs)
        if raw_root.is_symlink() or not raw_root.is_dir():
            raise ValueError("A real, pre-provisioned sandbox root filesystem is required")
        self.rootfs = raw_root.resolve()
        for mountpoint in ("proc", "dev"):
            target = self.rootfs / mountpoint
            if target.is_symlink() or not target.is_dir():
                raise ValueError(f"Sandbox root filesystem must contain a real /{mountpoint} directory")
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, int) or not 1 <= timeout_seconds <= MAX_TIMEOUT_SECONDS:
            raise ValueError("timeout_seconds must be between 1 and 60")
        if isinstance(output_limit, bool) or not isinstance(output_limit, int) or not 1 <= output_limit <= MAX_OUTPUT_BYTES:
            raise ValueError("output_limit must be between 1 and 262144")
        if (isinstance(memory_limit_bytes, bool) or not isinstance(memory_limit_bytes, int)
                or not 1 <= memory_limit_bytes <= MAX_MEMORY_LIMIT_BYTES):
            raise ValueError("memory_limit_bytes must be between 1 and 8589934592")
        self.timeout_seconds = timeout_seconds
        self.output_limit = output_limit
        self.memory_limit_bytes = memory_limit_bytes
        self.allowed_executables = (frozenset(allowed_executables)
                                    if allowed_executables is not None else None)

    @classmethod
    def from_manifest(cls, rootfs, manifest_path, artifact_path, *,
                      host_arch=None, require_bubblewrap=True, **kwargs):
        """Construct only when the pinned image manifest and rootfs validate."""
        from sandbox_image import validate_sandbox_manifest

        report = validate_sandbox_manifest(
            manifest_path, artifact_path, rootfs,
            host_arch=host_arch, require_bubblewrap=require_bubblewrap,
        )
        if not report.get("ready"):
            raise SandboxUnavailable(
                "Sandbox image failed readiness validation: "
                + ", ".join(report.get("errors", ["unknown_validation_error"]))
            )
        executables = report.get("runtime_executables")
        if not isinstance(executables, list) or not executables:
            raise SandboxUnavailable("Sandbox manifest did not provide a runtime allowlist")
        if "allowed_executables" in kwargs:
            raise ValueError("allowed_executables is controlled by the validated manifest")
        return cls(rootfs, allowed_executables=executables, **kwargs)

    def run(self, argv, workspace):
        """Run one sandbox at a time in this process; reject saturation immediately."""
        if not _SANDBOX_SLOT.acquire(blocking=False):
            raise SandboxUnavailable("The per-process sandbox concurrency limit is occupied")
        try:
            return self._run_with_slot(argv, workspace)
        finally:
            _SANDBOX_SLOT.release()

    def _run_with_slot(self, argv, workspace):
        """Run argv inside bubblewrap while holding the process-wide sandbox slot."""
        if not isinstance(argv, (list, tuple)) or not argv or any(not isinstance(x, str) or not x or "\x00" in x for x in argv):
            raise ValueError("argv must be a non-empty list of non-empty strings")
        executable = argv[0]
        if not executable.startswith("/") or executable.startswith("//"):
            raise ValueError("Executable must be an absolute path inside the sandbox root")
        if self.allowed_executables is not None and executable not in self.allowed_executables:
            raise ValueError("Executable is not allowed by the validated sandbox manifest")
        if not (self.rootfs / executable.lstrip("/")).is_file():
            raise ValueError("Executable is not present in the sandbox root filesystem")
        work = Path(workspace)
        if work.is_symlink() or not work.is_dir():
            raise ValueError("Workspace must be an existing, non-symlink directory")
        work = work.resolve()
        try:
            if next(work.iterdir(), None) is not None:
                raise ValueError("Workspace must be empty to prevent exposing existing host or repository files")
        except OSError as exc:
            raise ValueError("Workspace must be readable and empty") from exc
        bwrap = shutil.which("bwrap")
        if not bwrap:
            raise SandboxUnavailable("bubblewrap is required; benchmark execution is disabled")
        command = [
            bwrap, "--die-with-parent", "--new-session",
            "--unshare-user", "--unshare-ipc", "--unshare-pid",
            "--unshare-net", "--unshare-uts", "--unshare-cgroup-try",
            "--disable-userns", "--assert-userns-disabled", "--cap-drop", "ALL",
            "--ro-bind", str(self.rootfs), "/",
            "--dir", "/workspace", "--size", str(MAX_WORKSPACE_TMPFS_BYTES),
            "--tmpfs", "/workspace",
            "--proc", "/proc", "--dev", "/dev", "--dir", "/tmp",
            "--size", str(MAX_TMPFS_BYTES), "--tmpfs", "/tmp",
            "--chdir", "/workspace", "--clearenv",
            "--setenv", "PATH", "/usr/bin:/bin",
            "--setenv", "HOME", "/tmp",
            "--", *argv,
        ]

        if os.name != "posix":
            raise SandboxUnavailable("Per-sandbox cgroup attachment requires a POSIX host")
        cgroup_root = os.environ.get("GOOBER_SANDBOX_CGROUP_ROOT")
        if not cgroup_root:
            raise SandboxUnavailable("A delegated cgroup-v2 root is required for sandbox execution")
        try:
            cgroup = SandboxCgroup.create(
                cgroup_root, memory_limit_bytes=self.memory_limit_bytes,
            )
        except SandboxCgroupError as exc:
            raise SandboxUnavailable("Unable to enforce per-sandbox cgroup limits") from exc

        launcher = Path(__file__).with_name("sandbox_launcher.py")
        if not launcher.is_file():
            try:
                cgroup.cleanup()
            except SandboxCgroupError as exc:
                raise SandboxUnavailable("Unable to clean up sandbox cgroup") from exc
            raise SandboxUnavailable("The trusted sandbox launcher is missing")
        launch_command = [
            sys.executable, str(launcher), str(cgroup.path),
            str(self.timeout_seconds), str(self.output_limit),
            str(self.memory_limit_bytes), "--", *command,
        ]

        stdout_file = None
        try:
            stdout_file = tempfile.TemporaryFile()
            stderr_file = tempfile.TemporaryFile()
        except OSError as exc:
            if stdout_file is not None:
                stdout_file.close()
            try:
                cgroup.cleanup()
            except SandboxCgroupError as cleanup_exc:
                raise SandboxUnavailable("Unable to clean up sandbox cgroup") from cleanup_exc
            raise SandboxUnavailable("Unable to create bounded sandbox output files") from exc

        with stdout_file, stderr_file:
            try:
                process = subprocess.Popen(
                    launch_command, stdin=subprocess.DEVNULL, stdout=stdout_file, stderr=stderr_file,
                    close_fds=True, cwd="/",
                    env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"},
                    start_new_session=True,
                )
                try:
                    process.communicate(timeout=self.timeout_seconds)
                except subprocess.TimeoutExpired:
                    # Kill the launcher group; cgroup cleanup below also catches detached descendants.
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.communicate()
                    return {"status": "timeout", "returncode": None, "stdout": "", "stderr": ""}
                returncode = process.returncode
            except (OSError, subprocess.SubprocessError) as exc:
                raise SandboxUnavailable("Unable to start or supervise sandbox process") from exc
            finally:
                try:
                    cgroup.cleanup()
                except SandboxCgroupError as exc:
                    raise SandboxUnavailable("Unable to clean up sandbox cgroup") from exc
            stdout_file.seek(0)
            stderr_file.seek(0)
            stdout = stdout_file.read(self.output_limit).decode("utf-8", "replace")
            stderr = stderr_file.read(self.output_limit).decode("utf-8", "replace")
        return {"status": "completed", "returncode": returncode,
                "stdout": stdout, "stderr": stderr}
