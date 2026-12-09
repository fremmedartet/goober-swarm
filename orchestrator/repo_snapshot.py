"""Create bounded, private snapshots of repository trees without following links."""
import hashlib
import os
import shutil
import stat
import tempfile
from pathlib import Path


class SnapshotError(RuntimeError):
    """The source tree cannot be copied safely within configured limits."""


DEFAULT_LIMITS = {
    "max_files": 10_000,
    "max_file_bytes": 8 * 1024 * 1024,
    "max_total_bytes": 64 * 1024 * 1024,
    "max_depth": 32,
    "max_path_bytes": 1024,
}
EXCLUDED_NAMES = frozenset({
    ".git", ".goober", ".goober_swarm.db", ".ssh", ".aws", ".azure",
    ".kube", ".gnupg", ".netrc", ".npmrc", ".pypirc", ".docker",
    ".terraform", ".git-credentials", "id_rsa", "id_ed25519", "id_ecdsa",
    "id_dsa",
})
_SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx")
_CHUNK = 128 * 1024


def _excluded(name):
    lowered = name.lower()
    return (
        lowered in EXCLUDED_NAMES
        or lowered.startswith(".env")
        or lowered.endswith(_SECRET_SUFFIXES)
        or lowered.startswith("service-account") and lowered.endswith(".json")
    )


def _same_object(before, after):
    return (
        before.st_dev == after.st_dev
        and before.st_ino == after.st_ino
        and stat.S_IFMT(before.st_mode) == stat.S_IFMT(after.st_mode)
        and before.st_size == after.st_size
        and before.st_mtime_ns == after.st_mtime_ns
        and before.st_ctime_ns == after.st_ctime_ns
    )


def snapshot_repository(source_root, destination_parent, *, limits=None):
    """Copy a trusted tree to a new private directory; return it only on success.

    Source and destination paths must be trusted absolute paths, not model input.
    The caller must quiesce source writes; metadata checks detect ordinary races
    but cannot provide a filesystem-level point-in-time snapshot.
    """
    cfg = dict(DEFAULT_LIMITS)
    if limits is not None:
        unknown = set(limits) - set(cfg)
        if unknown:
            raise ValueError("unknown snapshot limit")
        cfg.update(limits)
    for key, value in cfg.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{key} must be a positive integer")

    source = Path(source_root)
    parent = Path(destination_parent)
    if not source.is_absolute() or not parent.is_absolute():
        raise ValueError("source_root and destination_parent must be absolute")
    root_lstat = os.lstat(source)
    if not stat.S_ISDIR(root_lstat.st_mode):
        raise SnapshotError("source root must be a real directory")
    parent_lstat = os.lstat(parent)
    if not stat.S_ISDIR(parent_lstat.st_mode):
        raise SnapshotError("destination parent must be a real directory")

    root_fd = os.open(source, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    target = None
    target_fd = None
    counters = {"files": 0, "bytes": 0}
    entries = []
    try:
        root_stat = os.fstat(root_fd)
        if not _same_object(root_lstat, root_stat):
            raise SnapshotError("source root changed while opening")
        target = Path(tempfile.mkdtemp(prefix="goober-snapshot-", dir=str(parent)))
        target_fd = os.open(target, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        _copy_directory(root_fd, target_fd, root_stat.st_dev, "", 0, cfg, counters, entries)
        if not _same_object(root_stat, os.fstat(root_fd)):
            raise SnapshotError("source root changed during snapshot")
        os.fsync(target_fd)
        return {
            "path": str(target),
            "files": counters["files"],
            "bytes": counters["bytes"],
            "entries": sorted(entries, key=lambda item: item["path"]),
        }
    except Exception:
        if target is not None:
            shutil.rmtree(target, ignore_errors=True)
        raise
    finally:
        if target_fd is not None:
            os.close(target_fd)
        os.close(root_fd)


def _copy_directory(src_fd, dst_fd, root_dev, prefix, depth, cfg, counters, entries):
    if depth > cfg["max_depth"]:
        raise SnapshotError("directory depth limit exceeded")
    before_dir = os.fstat(src_fd)
    try:
        names = sorted(os.listdir(src_fd))
    except OSError as exc:
        raise SnapshotError("unable to list source directory") from exc

    for name in names:
        if _excluded(name):
            continue
        if name in (".", "..") or "/" in name or "\x00" in name:
            raise SnapshotError("invalid source entry name")
        rel = f"{prefix}/{name}" if prefix else name
        if len(os.fsencode(rel)) > cfg["max_path_bytes"]:
            raise SnapshotError("path length limit exceeded")
        try:
            item = os.stat(name, dir_fd=src_fd, follow_symlinks=False)
        except OSError as exc:
            raise SnapshotError("source entry changed during traversal") from exc
        if item.st_dev != root_dev:
            raise SnapshotError("cross-device entry rejected")
        if stat.S_ISLNK(item.st_mode):
            raise SnapshotError("symbolic links are not allowed in snapshots")
        if stat.S_ISDIR(item.st_mode):
            child_src = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=src_fd)
            try:
                opened = os.fstat(child_src)
                if not _same_object(item, opened):
                    raise SnapshotError("directory changed during traversal")
                os.mkdir(name, 0o700, dir_fd=dst_fd)
                child_dst = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dst_fd)
                try:
                    _copy_directory(child_src, child_dst, root_dev, rel, depth + 1,
                                    cfg, counters, entries)
                    if not _same_object(opened, os.fstat(child_src)):
                        raise SnapshotError("directory changed during snapshot")
                    os.fsync(child_dst)
                finally:
                    os.close(child_dst)
            finally:
                os.close(child_src)
        elif stat.S_ISREG(item.st_mode):
            if item.st_nlink != 1:
                raise SnapshotError("multiply-linked files are not allowed")
            if item.st_size > cfg["max_file_bytes"]:
                raise SnapshotError("file size limit exceeded")
            if counters["files"] + 1 > cfg["max_files"]:
                raise SnapshotError("file count limit exceeded")
            if counters["bytes"] + item.st_size > cfg["max_total_bytes"]:
                raise SnapshotError("total snapshot size limit exceeded")
            src_file = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=src_fd)
            try:
                opened = os.fstat(src_file)
                if not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1 or not _same_object(item, opened):
                    raise SnapshotError("file changed or is not a regular single-link file")
                dst_file = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                   0o600, dir_fd=dst_fd)
                digest = hashlib.sha256()
                copied = 0
                executable = bool(opened.st_mode & 0o111)
                try:
                    while True:
                        block = os.read(src_file, _CHUNK)
                        if not block:
                            break
                        copied += len(block)
                        if copied > cfg["max_file_bytes"] or counters["bytes"] + copied > cfg["max_total_bytes"]:
                            raise SnapshotError("snapshot size limit exceeded while reading")
                        digest.update(block)
                        view = memoryview(block)
                        while view:
                            written = os.write(dst_file, view)
                            if written <= 0:
                                raise SnapshotError("short write while creating snapshot")
                            view = view[written:]
                    after = os.fstat(src_file)
                    if copied != opened.st_size or not _same_object(opened, after):
                        raise SnapshotError("file changed during snapshot")
                    os.fchmod(dst_file, 0o700 if executable else 0o600)
                    os.fsync(dst_file)
                finally:
                    os.close(dst_file)
                counters["files"] += 1
                counters["bytes"] += copied
                entries.append({"path": rel, "size": copied, "sha256": digest.hexdigest(),
                                "executable": executable})
            finally:
                os.close(src_file)
        else:
            raise SnapshotError("special filesystem entries are not allowed")

    if not _same_object(before_dir, os.fstat(src_fd)):
        raise SnapshotError("directory changed during snapshot")
    os.fsync(dst_fd)
