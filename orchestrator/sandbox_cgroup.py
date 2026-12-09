"""Delegated cgroup-v2 resource limits for one restricted sandbox process tree."""
import os
from pathlib import Path
import tempfile
import time


class SandboxCgroupError(RuntimeError):
    """The delegated cgroup boundary is unavailable or could not be enforced."""


class SandboxCgroup:
    REQUIRED_CONTROLLERS = frozenset({"cpu", "memory", "pids"})

    @classmethod
    def create(cls, delegated_root, *, memory_limit_bytes, cpu_quota=100000,
               cpu_period=100000, pids_limit=32):
        root = Path(delegated_root)
        if root.is_symlink() or not root.is_dir():
            raise SandboxCgroupError("A delegated cgroup-v2 directory is required")
        try:
            available = set((root / "cgroup.controllers").read_text().split())
            enabled = set((root / "cgroup.subtree_control").read_text().split())
        except OSError as exc:
            raise SandboxCgroupError("Unable to inspect delegated cgroup controllers") from exc
        if not cls.REQUIRED_CONTROLLERS.issubset(available):
            raise SandboxCgroupError("Required cpu, memory, and pids controllers are unavailable")
        missing = cls.REQUIRED_CONTROLLERS - enabled
        if missing:
            try:
                (root / "cgroup.subtree_control").write_text(
                    " ".join("+" + name for name in sorted(missing))
                )
                enabled = set((root / "cgroup.subtree_control").read_text().split())
            except OSError as exc:
                raise SandboxCgroupError(
                    "Unable to enable delegated cgroup controllers; ensure the service has an empty delegation root"
                ) from exc
        if not cls.REQUIRED_CONTROLLERS.issubset(enabled):
            raise SandboxCgroupError("Delegated cpu, memory, and pids controllers are not enabled")
        try:
            path = Path(tempfile.mkdtemp(prefix="goober-sandbox-", dir=root))
            (path / "memory.max").write_text(str(memory_limit_bytes))
            (path / "cpu.max").write_text(f"{cpu_quota} {cpu_period}")
            (path / "pids.max").write_text(str(pids_limit))
            if (path / "memory.swap.max").exists():
                (path / "memory.swap.max").write_text("0")
            if (path / "memory.oom.group").exists():
                (path / "memory.oom.group").write_text("1")
            if not (path / "cgroup.procs").exists() or not (path / "cgroup.kill").exists() or not (path / "cgroup.events").exists():
                raise SandboxCgroupError("Required cgroup-v2 process-control files are unavailable")
            return cls(path)
        except SandboxCgroupError:
            try:
                path.rmdir()
            except (OSError, UnboundLocalError):
                pass
            raise
        except (OSError, ValueError) as exc:
            try:
                path.rmdir()
            except (OSError, UnboundLocalError):
                pass
            raise SandboxCgroupError("Unable to configure sandbox cgroup limits") from exc

    def __init__(self, path):
        self.path = Path(path)

    def attach_current_process(self):
        try:
            (self.path / "cgroup.procs").write_text(str(os.getpid()))
        except OSError as exc:
            raise SandboxCgroupError("Unable to place sandbox launcher in its cgroup") from exc

    def kill_all(self):
        try:
            (self.path / "cgroup.kill").write_text("1")
        except OSError as exc:
            raise SandboxCgroupError("Unable to kill all processes in sandbox cgroup") from exc

    def cleanup(self, *, timeout_seconds=2):
        self.kill_all()
        deadline = time.monotonic() + timeout_seconds
        events = self.path / "cgroup.events"
        while time.monotonic() < deadline:
            try:
                populated = dict(
                    line.split() for line in events.read_text().splitlines()
                    if len(line.split()) == 2
                ).get("populated")
            except OSError as exc:
                raise SandboxCgroupError("Unable to inspect sandbox cgroup cleanup state") from exc
            if populated == "0":
                try:
                    self.path.rmdir()
                    return
                except OSError as exc:
                    raise SandboxCgroupError("Sandbox cgroup did not become removable") from exc
            time.sleep(0.02)
        raise SandboxCgroupError("Sandbox cgroup still contains processes after cleanup")
