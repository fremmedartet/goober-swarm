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
_SNAPSHOT_ID = re.compile(r"^[0-9a-f]{64}$")
_WORKSPACE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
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
    ancestor_paths = set()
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
        components = path.split("/")
        if (path in ancestor_paths
                or any("/".join(components[:index]) in baseline
                       for index in range(1, len(components)))):
            raise ValueError("baseline contains file and descendant paths")
        ancestor_paths.update("/".join(components[:index])
                              for index in range(1, len(components)))
        baseline[path] = {"size": size, "sha256": digest, "executable": executable}
    return baseline


def _validate_baseline_record(record, cfg, *, expected_snapshot_id=None, expected_workspace_id=None):
    """Validate the identity-bearing record returned by SnapshotBaselineStore.load()."""
    fields = {"snapshot_id", "workspace_id", "files", "bytes", "entries"}
    if not isinstance(record, dict) or set(record) != fields:
        raise ValueError("malformed snapshot baseline record")
    snapshot_id, workspace_id = record["snapshot_id"], record["workspace_id"]
    if not isinstance(snapshot_id, str) or not _SNAPSHOT_ID.fullmatch(snapshot_id):
        raise ValueError("invalid baseline snapshot_id")
    if not isinstance(workspace_id, str) or not _WORKSPACE_ID.fullmatch(workspace_id):
        raise ValueError("invalid baseline workspace_id")
    if not isinstance(expected_snapshot_id, str) or not _SNAPSHOT_ID.fullmatch(expected_snapshot_id):
        raise ValueError("expected_snapshot_id must be supplied from trusted task state")
    if not isinstance(expected_workspace_id, str) or not _WORKSPACE_ID.fullmatch(expected_workspace_id):
        raise ValueError("expected_workspace_id must be supplied from trusted task state")
    if snapshot_id != expected_snapshot_id:
        raise SnapshotError("baseline snapshot identity does not match trusted task identity")
    if workspace_id != expected_workspace_id:
        raise SnapshotError("baseline workspace identity does not match trusted task identity")
    baseline = _validate_baseline(record["entries"], cfg)
    files, total = record["files"], sum(item["size"] for item in baseline.values())
    if isinstance(files, bool) or not isinstance(files, int) or files != len(baseline):
        raise ValueError("baseline record file count mismatch")
    if isinstance(record["bytes"], bool) or not isinstance(record["bytes"], int) or record["bytes"] != total:
        raise ValueError("baseline record byte count mismatch")
    return snapshot_id, workspace_id, baseline


def plan_snapshot_changes(snapshot_root, baseline_record, *, expected_snapshot_id,
                           expected_workspace_id, limits=None):
    """Return a deterministic add/update/delete plan without touching a live repo.

    The baseline record must come from SnapshotBaselineStore.load() and be retained
    in trusted orchestrator task state. This validates its identity-bearing shape.
    """
    cfg = dict(DEFAULT_LIMITS)
    if limits is not None:
        if not isinstance(limits, dict) or set(limits) - set(cfg):
            raise ValueError("unknown snapshot planning limit")
        cfg.update(limits)
    for key, value in cfg.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{key} must be a positive integer")

    snapshot_id, workspace_id, baseline = _validate_baseline_record(
        baseline_record, cfg, expected_snapshot_id=expected_snapshot_id,
        expected_workspace_id=expected_workspace_id)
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

    planned_paths = set()
    planned_ancestors = set()
    for item in plan:
        path = item["path"]
        components = path.split("/")
        if (path in planned_ancestors
                or any("/".join(components[:index]) in planned_paths
                       for index in range(1, len(components)))):
            raise SnapshotError("snapshot changes include unsupported file/directory path transition")
        planned_paths.add(path)
        planned_ancestors.update("/".join(components[:index])
                                 for index in range(1, len(components)))

    return {
        "status": "planned",
        "snapshot_id": snapshot_id,
        "workspace_id": workspace_id,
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


def _validate_conflict_plan(plan, baseline, cfg):
    if not isinstance(plan, dict) or set(plan) != {
            "status", "snapshot_id", "workspace_id", "files", "bytes", "changed_files", "plan"}:
        raise ValueError("malformed snapshot plan")
    if plan["status"] != "planned":
        raise ValueError("snapshot plan is not in planned state")
    for key in ("files", "bytes", "changed_files"):
        value = plan[key]
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("invalid snapshot plan counter")
    if plan["files"] > cfg["max_files"] or plan["bytes"] > cfg["max_total_bytes"]:
        raise ValueError("snapshot plan exceeds configured limits")
    items = plan["plan"]
    if not isinstance(items, list) or len(items) != plan["changed_files"]:
        raise ValueError("invalid snapshot plan entries")
    if len(items) > cfg["max_files"]:
        raise ValueError("snapshot plan file count exceeds limit")

    validated = []
    previous = None
    seen = set()
    proposed_bytes = 0
    proposed_files = 0
    for item in items:
        fields = {"action", "path", "baseline_sha256", "snapshot_sha256", "size", "executable"}
        if not isinstance(item, dict) or set(item) != fields:
            raise ValueError("malformed snapshot plan entry")
        path = _validate_relative_path(item["path"], cfg["max_path_bytes"])
        if path in seen or (previous is not None and path <= previous):
            raise ValueError("duplicate or unordered snapshot plan path")
        components = path.split("/")
        if any("/".join(components[:index]) in seen for index in range(1, len(components))):
            raise ValueError("snapshot plan contains file and descendant paths")
        seen.add(path)
        previous = path
        action = item["action"]
        old = baseline.get(path)
        if action == "add":
            if old is not None or item["baseline_sha256"] is not None:
                raise ValueError("forged snapshot addition")
            if not isinstance(item["snapshot_sha256"], str) or not _DIGEST.fullmatch(item["snapshot_sha256"]):
                raise ValueError("invalid addition digest")
            if isinstance(item["size"], bool) or not isinstance(item["size"], int) or not 0 <= item["size"] <= cfg["max_file_bytes"]:
                raise ValueError("invalid addition size")
            if not isinstance(item["executable"], bool):
                raise ValueError("invalid addition executable flag")
            proposed_bytes += item["size"]
            proposed_files += 1
        elif action == "update":
            if old is None or item["baseline_sha256"] != old["sha256"]:
                raise ValueError("forged snapshot update")
            if not isinstance(item["snapshot_sha256"], str) or not _DIGEST.fullmatch(item["snapshot_sha256"]):
                raise ValueError("invalid update digest")
            if isinstance(item["size"], bool) or not isinstance(item["size"], int) or not 0 <= item["size"] <= cfg["max_file_bytes"]:
                raise ValueError("invalid update size")
            if not isinstance(item["executable"], bool):
                raise ValueError("invalid update executable flag")
            if (item["snapshot_sha256"], item["size"], item["executable"]) == (
                    old["sha256"], old["size"], old["executable"]):
                raise ValueError("no-op snapshot update")
            proposed_bytes += item["size"]
            proposed_files += 1
        elif action == "delete":
            if old is None or item["baseline_sha256"] != old["sha256"]:
                raise ValueError("forged snapshot deletion")
            if any(item[key] is not None for key in ("snapshot_sha256", "size", "executable")):
                raise ValueError("malformed snapshot deletion")
        else:
            raise ValueError("unknown snapshot plan action")
        if proposed_bytes > cfg["max_total_bytes"]:
            raise ValueError("proposed snapshot content exceeds total size limit")
        validated.append((path, action, old))
    if plan["files"] < proposed_files or plan["bytes"] < proposed_bytes:
        raise ValueError("snapshot plan counters understate proposed files or bytes")
    return validated


def _open_workspace_parent(root_fd, root_stat, path):
    parts = path.split("/")
    current_fd = os.dup(root_fd)
    opened_dirs = []
    try:
        for component in parts[:-1]:
            try:
                before = os.stat(component, dir_fd=current_fd, follow_symlinks=False)
            except FileNotFoundError:
                # Keep the deepest existing parent and its ancestry open so the
                # caller can verify both the traversed chain and this missing
                # component before reporting that the path is absent.
                return current_fd, None, opened_dirs, component
            except OSError as exc:
                raise SnapshotError("unable to inspect workspace parent") from exc
            if (not stat.S_ISDIR(before.st_mode) or before.st_dev != root_stat.st_dev):
                raise SnapshotError("unsafe workspace parent directory")
            child_fd = None
            parent_copy = None
            try:
                child_fd = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                    dir_fd=current_fd)
                opened = os.fstat(child_fd)
                if not _same_object(before, opened):
                    raise SnapshotError("workspace parent changed during traversal")
                parent_copy = os.dup(current_fd)
                opened_dirs.append((parent_copy, component, opened))
                parent_copy = None
                os.close(current_fd)
                current_fd, child_fd = child_fd, None
            finally:
                if child_fd is not None:
                    os.close(child_fd)
                if parent_copy is not None:
                    os.close(parent_copy)
        return current_fd, parts[-1], opened_dirs, None
    except Exception:
        os.close(current_fd)
        for parent_fd, _, _ in opened_dirs:
            os.close(parent_fd)
        raise


def check_snapshot_plan_conflicts(workspace_root, baseline_record, plan, *,
                                  expected_snapshot_id, expected_workspace_id, limits=None):
    """Read-only descriptor-relative comparison of planned targets with their baseline.

    The baseline record must come from SnapshotBaselineStore.load(). The expected
    IDs must come from trusted orchestrator task state, not the plan or task process.
    The plan must match both identities before the workspace is opened.
    """
    cfg = dict(DEFAULT_LIMITS)
    if limits is not None:
        if not isinstance(limits, dict) or set(limits) - set(cfg):
            raise ValueError("unknown snapshot conflict-check limit")
        cfg.update(limits)
    for key, value in cfg.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{key} must be a positive integer")
    snapshot_id, workspace_id, baseline = _validate_baseline_record(
        baseline_record, cfg, expected_snapshot_id=expected_snapshot_id,
        expected_workspace_id=expected_workspace_id)
    if (not isinstance(plan, dict) or plan.get("snapshot_id") != snapshot_id
            or plan.get("workspace_id") != workspace_id):
        raise SnapshotError("snapshot plan identity does not match trusted baseline")
    items = _validate_conflict_plan(plan, baseline, cfg)

    root = Path(workspace_root)
    if not root.is_absolute():
        raise ValueError("workspace_root must be an absolute trusted path")
    root_before = os.lstat(root)
    if not stat.S_ISDIR(root_before.st_mode):
        raise SnapshotError("workspace root must be a real directory")
    root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    results = []
    checked_bytes = 0
    try:
        root_opened = os.fstat(root_fd)
        if not _same_object(root_before, root_opened):
            raise SnapshotError("workspace root changed while opening")
        for path, action, old in items:
            parent_fd, name, opened_dirs, missing_component = _open_workspace_parent(
                root_fd, root_opened, path)
            if name is None:
                try:
                    if (not _same_object(root_opened, os.fstat(root_fd))
                            or not _same_object(root_before, os.lstat(root))):
                        raise SnapshotError("workspace root changed during conflict check")
                    try:
                        os.stat(missing_component, dir_fd=parent_fd, follow_symlinks=False)
                    except FileNotFoundError:
                        pass
                    except OSError as exc:
                        raise SnapshotError("unable to recheck missing workspace parent") from exc
                    else:
                        raise SnapshotError("workspace parent appeared during conflict check")
                    for parent_fd_check, component, expected_dir in opened_dirs:
                        current_dir = os.stat(component, dir_fd=parent_fd_check,
                                              follow_symlinks=False)
                        if not _same_object(expected_dir, current_dir):
                            raise SnapshotError("workspace parent replaced during conflict check")
                    results.append({"path": path, "action": action, "conflict": action != "add",
                                    "reason": "parent_missing"})
                finally:
                    os.close(parent_fd)
                    for parent_fd_check, _, _ in opened_dirs:
                        os.close(parent_fd_check)
                continue
            try:
                try:
                    target = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
                except FileNotFoundError:
                    exists = False
                    target = None
                except OSError as exc:
                    raise SnapshotError("unable to inspect workspace target") from exc
                if action == "add":
                    conflict = target is not None
                    reason = "target_exists" if conflict else "clear"
                elif target is None:
                    conflict, reason = True, "target_missing"
                elif not stat.S_ISREG(target.st_mode) or target.st_nlink != 1 or target.st_dev != root_opened.st_dev:
                    conflict, reason = True, "target_not_regular_single_link_file"
                else:
                    file_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
                    try:
                        opened = os.fstat(file_fd)
                        if (not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1
                                or opened.st_dev != root_opened.st_dev or not _same_object(target, opened)):
                            raise SnapshotError("workspace target changed while opening")
                        digest = hashlib.sha256()
                        size = 0
                        while True:
                            block = os.read(file_fd, _CHUNK)
                            if not block:
                                break
                            size += len(block)
                            checked_bytes += len(block)
                            if size > cfg["max_file_bytes"]:
                                raise SnapshotError("workspace target exceeds file size limit")
                            if checked_bytes > cfg["max_total_bytes"]:
                                raise SnapshotError("workspace conflict-check byte limit exceeded")
                            digest.update(block)
                        after = os.fstat(file_fd)
                        if size != opened.st_size or not _same_object(opened, after):
                            raise SnapshotError("workspace target changed while reading")
                        try:
                            target_after = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
                        except OSError as exc:
                            raise SnapshotError("workspace target disappeared during conflict check") from exc
                        if (not stat.S_ISREG(target_after.st_mode) or target_after.st_nlink != 1
                                or not _same_object(opened, target_after)):
                            raise SnapshotError("workspace target was replaced during conflict check")
                        current = (digest.hexdigest(), size, bool(opened.st_mode & 0o111))
                        expected = (old["sha256"], old["size"], old["executable"])
                        conflict = current != expected
                        reason = "baseline_mismatch" if conflict else "clear"
                    finally:
                        os.close(file_fd)
                if not _same_object(root_opened, os.fstat(root_fd)):
                    raise SnapshotError("workspace root changed during conflict check")
                for parent_fd_check, component, expected_dir in opened_dirs:
                    current_dir = os.stat(component, dir_fd=parent_fd_check, follow_symlinks=False)
                    if not _same_object(expected_dir, current_dir):
                        raise SnapshotError("workspace parent replaced during conflict check")
                results.append({"path": path, "action": action, "conflict": conflict, "reason": reason})
            finally:
                os.close(parent_fd)
                for parent_fd_check, _, _ in opened_dirs:
                    os.close(parent_fd_check)
        if not _same_object(root_opened, os.fstat(root_fd)) or not _same_object(root_before, os.lstat(root)):
            raise SnapshotError("workspace root changed during conflict check")
    finally:
        os.close(root_fd)
    return {"status": "checked", "conflicts": sum(item["conflict"] for item in results),
            "results": results}
