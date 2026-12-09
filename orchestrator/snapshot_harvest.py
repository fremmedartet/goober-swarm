"""Read-only, bounded change planning for an untrusted task snapshot.

This module does not apply changes or inspect/mutate a live repository. The caller
must supply an orchestrator-owned baseline; never pass task/model-provided data.
"""
import hashlib
import os
import re
import stat
from pathlib import Path

from repo_snapshot import DEFAULT_LIMITS, SnapshotError, _excluded, _same_object

_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_CHUNK = 128 * 1024


def _validate_relative_path(value, max_path_bytes):
    if not isinstance(value, str) or not value or value.startswith("/") or "\\" in value or "\x00" in value:
        raise SnapshotError("invalid relative path")
    try:
        encoded = value.encode("utf-8", "strict")
    except UnicodeError as exc:
        raise SnapshotError("invalid path encoding") from exc
    if len(encoded) > max_path_bytes:
        raise SnapshotError("path length limit exceeded")
    parts = value.split("/")
    if any(part in ("", ".", "..") or "/" in part or "\\" in part or "\x00" in part
           or _excluded(part) for part in parts):
        raise SnapshotError("unsafe or excluded path")
    return value


def _validate_baseline(entries, cfg):
    if not isinstance(entries, (list, tuple)):
        raise ValueError("baseline entries must be a list or tuple")
    baseline = {}
    total_bytes = 0
    if len(entries) > cfg["max_files"]:
        raise ValueError("baseline file count exceeds planning limit")
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"path", "size", "sha256", "executable"}:
            raise ValueError("malformed trusted baseline entry")
        path = _validate_relative_path(entry["path"], cfg["max_path_bytes"])
        size = entry["size"]
        digest = entry["sha256"]
        executable = entry["executable"]
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise ValueError("invalid baseline size")
        if size > cfg["max_file_bytes"]:
            raise ValueError("baseline file exceeds planning size limit")
        total_bytes += size
        if total_bytes > cfg["max_total_bytes"]:
            raise ValueError("baseline total size exceeds planning limit")
        if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
            raise ValueError("invalid baseline digest")
        if not isinstance(executable, bool):
            raise ValueError("invalid baseline executable flag")
        if path in baseline:
            raise ValueError("duplicate baseline path")
        baseline[path] = {"size": size, "sha256": digest, "executable": executable}
    return baseline


def plan_snapshot_changes(snapshot_root, baseline_entries, *, limits=None):
    """Return a deterministic add/update/delete plan without touching a live repo.

    The root path and baseline must be selected and retained by trusted orchestrator
    code. This function validates baseline shape, but cannot authenticate its origin.
    """
    cfg = dict(DEFAULT_LIMITS)
    if limits is not None:
        if not isinstance(limits, dict) or set(limits) - set(cfg):
            raise ValueError("unknown snapshot planning limit")
        cfg.update(limits)
    for key, value in cfg.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{key} must be a positive integer")

    baseline = _validate_baseline(baseline_entries, cfg)
    root = Path(snapshot_root)
    root_before = os.lstat(root)
    if not stat.S_ISDIR(root_before.st_mode):
        raise SnapshotError("snapshot root must be a real directory")
    root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        root_opened = os.fstat(root_fd)
        if not _same_object(root_before, root_opened):
            raise SnapshotError("snapshot root changed while opening")
        harvested = {}
        counters = {"files": 0, "bytes": 0}
        _walk_snapshot(root_fd, root_opened.st_dev, "", 0, cfg, counters, harvested)
        if not _same_object(root_opened, os.fstat(root_fd)):
            raise SnapshotError("snapshot root changed during harvest")
    finally:
        os.close(root_fd)

    plan = []
    for path in sorted(set(baseline) | set(harvested)):
        before = baseline.get(path)
        after = harvested.get(path)
        if before is None:
            action = "add"
        elif after is None:
            action = "delete"
        elif (before["sha256"], before["size"], before["executable"]) != (
                after["sha256"], after["size"], after["executable"]):
            action = "update"
        else:
            continue
        plan.append({
            "action": action,
            "path": path,
            "baseline_sha256": before["sha256"] if before else None,
            "snapshot_sha256": after["sha256"] if after else None,
            "size": after["size"] if after else None,
            "executable": after["executable"] if after else None,
        })
    return {
        "status": "planned",
        "files": counters["files"],
        "bytes": counters["bytes"],
        "changed_files": len(plan),
        "plan": plan,
    }


def _walk_snapshot(directory_fd, root_dev, prefix, depth, cfg, counters, harvested):
    if depth > cfg["max_depth"]:
        raise SnapshotError("directory depth limit exceeded")
    before_dir = os.fstat(directory_fd)
    try:
        names = sorted(os.listdir(directory_fd))
    except OSError as exc:
        raise SnapshotError("unable to list snapshot directory") from exc

    for name in names:
        if name in ("", ".", "..") or "/" in name or "\\" in name or "\x00" in name:
            raise SnapshotError("invalid snapshot entry name")
        if _excluded(name):
            raise SnapshotError("excluded path found in task snapshot")
        relative = f"{prefix}/{name}" if prefix else name
        _validate_relative_path(relative, cfg["max_path_bytes"])
        try:
            item = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        except OSError as exc:
            raise SnapshotError("snapshot entry changed during traversal") from exc
        if item.st_dev != root_dev:
            raise SnapshotError("cross-device snapshot entry rejected")
        if stat.S_ISLNK(item.st_mode):
            raise SnapshotError("symbolic links are not allowed in task snapshots")
        if stat.S_ISDIR(item.st_mode):
            child_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory_fd)
            try:
                opened = os.fstat(child_fd)
                if not _same_object(item, opened):
                    raise SnapshotError("snapshot directory changed during traversal")
                _walk_snapshot(child_fd, root_dev, relative, depth + 1, cfg, counters, harvested)
                if not _same_object(opened, os.fstat(child_fd)):
                    raise SnapshotError("snapshot directory changed during harvest")
            finally:
                os.close(child_fd)
        elif stat.S_ISREG(item.st_mode):
            if item.st_nlink != 1:
                raise SnapshotError("multiply-linked snapshot files are not allowed")
            if item.st_size > cfg["max_file_bytes"]:
                raise SnapshotError("snapshot file size limit exceeded")
            if counters["files"] + 1 > cfg["max_files"]:
                raise SnapshotError("snapshot file count limit exceeded")
            if counters["bytes"] + item.st_size > cfg["max_total_bytes"]:
                raise SnapshotError("total harvested size limit exceeded")
            file_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
            try:
                opened = os.fstat(file_fd)
                if (not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1
                        or not _same_object(item, opened)):
                    raise SnapshotError("snapshot file changed or is not a regular single-link file")
                digest = hashlib.sha256()
                size = 0
                while True:
                    block = os.read(file_fd, _CHUNK)
                    if not block:
                        break
                    size += len(block)
                    if size > cfg["max_file_bytes"] or counters["bytes"] + size > cfg["max_total_bytes"]:
                        raise SnapshotError("harvest size limit exceeded while reading")
                    digest.update(block)
                if size != opened.st_size or not _same_object(opened, os.fstat(file_fd)):
                    raise SnapshotError("snapshot file changed during harvest")
                harvested[relative] = {
                    "size": size,
                    "sha256": digest.hexdigest(),
                    "executable": bool(opened.st_mode & 0o111),
                }
                counters["files"] += 1
                counters["bytes"] += size
            finally:
                os.close(file_fd)
        else:
            raise SnapshotError("special filesystem entries are not allowed in task snapshots")

    if not _same_object(before_dir, os.fstat(directory_fd)):
        raise SnapshotError("snapshot directory changed during harvest")
