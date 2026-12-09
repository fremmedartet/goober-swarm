"""Private, immutable, snapshot-ID-bound baseline records for the orchestrator.

The store must live outside task snapshots in a directory writable only by the
orchestrator. Its HMAC detects accidental or unauthorized record edits when the
store directory remains trusted; it is not protection against compromise of the
orchestrator UID or the store directory itself.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
from pathlib import Path

from repo_snapshot import DEFAULT_LIMITS, SnapshotError
from snapshot_harvest import _validate_baseline

_SCHEMA_VERSION = 1
_ID = re.compile(r"^[0-9a-f]{64}$")
_WORKSPACE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_TASK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_KEY_NAME = ".baseline-hmac-key"
_MAX_RECORD_BYTES = 8 * 1024 * 1024


class SnapshotBaselineError(SnapshotError):
    """A baseline store is unavailable, unsafe, or fails integrity checks."""


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise SnapshotBaselineError("duplicate JSON field in baseline record")
        result[key] = value
    return result


def _write_all(fd, data):
    view = memoryview(data)
    while view:
        count = os.write(fd, view)
        if count <= 0:
            raise SnapshotBaselineError("short write to baseline store")
        view = view[count:]


class SnapshotBaselineStore:
    """Create and load immutable baselines under a private orchestrator directory.

    The directory path and workspace identifier must come from trusted
    orchestrator configuration/state, never from a task or model request.
    """

    def __init__(self, store_root, *, limits=None):
        self.root = Path(store_root)
        if not self.root.is_absolute():
            raise ValueError("baseline store root must be absolute")
        self.limits = dict(DEFAULT_LIMITS)
        if limits is not None:
            if not isinstance(limits, dict) or set(limits) - set(self.limits):
                raise ValueError("unknown baseline store limit")
            self.limits.update(limits)
        for key, value in self.limits.items():
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{key} must be a positive integer")
        try:
            os.mkdir(self.root, 0o700)
        except FileExistsError:
            pass
        except OSError as exc:
            raise SnapshotBaselineError("unable to create baseline store directory") from exc
        self._root_fd = self._open_root()
        try:
            self._key = self._load_or_create_key()
        except Exception:
            os.close(self._root_fd)
            self._root_fd = None
            raise

    def close(self):
        if self._root_fd is not None:
            os.close(self._root_fd)
            self._root_fd = None
            self._key = None

    def __enter__(self):
        if self._root_fd is None:
            raise SnapshotBaselineError("baseline store is closed")
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def _open_root(self):
        before = os.lstat(self.root)
        if (not stat.S_ISDIR(before.st_mode) or before.st_uid != os.geteuid()
                or stat.S_IMODE(before.st_mode) & 0o077):
            raise SnapshotBaselineError("baseline store directory must be owner-only and owned by orchestrator UID")
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
            os.close(fd)
            raise SnapshotBaselineError("baseline store directory changed while opening")
        return fd

    def _check_private_file(self, info, label):
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o077):
            raise SnapshotBaselineError(f"unsafe {label} file")

    def _read_file(self, name, maximum, label):
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self._root_fd)
        try:
            before = os.fstat(fd)
            self._check_private_file(before, label)
            if before.st_size > maximum:
                raise SnapshotBaselineError(f"{label} file exceeds size limit")
            chunks = []
            total = 0
            while True:
                block = os.read(fd, min(65536, maximum + 1 - total))
                if not block:
                    break
                total += len(block)
                if total > maximum:
                    raise SnapshotBaselineError(f"{label} file exceeds size limit")
                chunks.append(block)
            after = os.fstat(fd)
            if ((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                    != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                    or total != after.st_size):
                raise SnapshotBaselineError(f"{label} file changed while reading")
            return b"".join(chunks)
        finally:
            os.close(fd)

    def _load_or_create_key(self):
        try:
            fd = os.open(_KEY_NAME, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=self._root_fd)
        except FileExistsError:
            key = self._read_file(_KEY_NAME, 32, "baseline signing key")
            if len(key) != 32:
                raise SnapshotBaselineError("invalid baseline signing key")
            return key
        try:
            key = secrets.token_bytes(32)
            _write_all(fd, key)
            os.fchmod(fd, 0o600)
            os.fsync(fd)
        except Exception:
            os.close(fd)
            try:
                os.unlink(_KEY_NAME, dir_fd=self._root_fd)
            except OSError:
                pass
            raise
        os.close(fd)
        os.fsync(self._root_fd)
        return key

    @staticmethod
    def _validate_workspace_id(workspace_id):
        if not isinstance(workspace_id, str) or not _WORKSPACE.fullmatch(workspace_id):
            raise ValueError("workspace_id must be a trusted opaque identifier")
        return workspace_id

    def create(self, workspace_id, entries):
        """Persist a new immutable baseline and return its unpredictable ID."""
        if self._root_fd is None:
            raise SnapshotBaselineError("baseline store is closed")
        workspace_id = self._validate_workspace_id(workspace_id)
        baseline = _validate_baseline(entries, self.limits)
        normalized = [
            {"path": path, "size": item["size"], "sha256": item["sha256"],
             "executable": item["executable"]}
            for path, item in sorted(baseline.items())
        ]
        payload = {
            "schema_version": _SCHEMA_VERSION,
            "snapshot_id": secrets.token_hex(32),
            "workspace_id": workspace_id,
            "files": len(normalized),
            "bytes": sum(item["size"] for item in normalized),
            "entries": normalized,
        }
        encoded = _canonical(payload)
        envelope = _canonical({
            "payload": payload,
            "hmac_sha256": hmac.new(self._key, encoded, hashlib.sha256).hexdigest(),
        })
        if len(envelope) > _MAX_RECORD_BYTES:
            raise SnapshotBaselineError("baseline record exceeds storage limit")
        name = payload["snapshot_id"] + ".json"
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=self._root_fd)
        try:
            _write_all(fd, envelope)
            os.fchmod(fd, 0o600)
            os.fsync(fd)
        except Exception:
            os.close(fd)
            try:
                os.unlink(name, dir_fd=self._root_fd)
                os.fsync(self._root_fd)
            except OSError:
                pass
            raise
        os.close(fd)
        os.fsync(self._root_fd)
        return payload["snapshot_id"]

    def load(self, snapshot_id, workspace_id):
        """Load a baseline only when both its random ID and workspace ID match."""
        if self._root_fd is None:
            raise SnapshotBaselineError("baseline store is closed")
        if not isinstance(snapshot_id, str) or not _ID.fullmatch(snapshot_id):
            raise ValueError("invalid snapshot_id")
        workspace_id = self._validate_workspace_id(workspace_id)
        raw = self._read_file(snapshot_id + ".json", _MAX_RECORD_BYTES, "baseline record")
        try:
            envelope = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise SnapshotBaselineError("invalid baseline record encoding") from exc
        if not isinstance(envelope, dict) or set(envelope) != {"payload", "hmac_sha256"}:
            raise SnapshotBaselineError("malformed baseline record envelope")
        payload = envelope["payload"]
        signature = envelope["hmac_sha256"]
        if not isinstance(payload, dict) or not isinstance(signature, str) or not re.fullmatch(r"[0-9a-f]{64}", signature):
            raise SnapshotBaselineError("malformed baseline record")
        expected = hmac.new(self._key, _canonical(payload), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise SnapshotBaselineError("baseline integrity check failed")
        required = {"schema_version", "snapshot_id", "workspace_id", "files", "bytes", "entries"}
        if (set(payload) != required or isinstance(payload["schema_version"], bool)
                or payload["schema_version"] != _SCHEMA_VERSION):
            raise SnapshotBaselineError("unsupported or malformed baseline schema")
        if payload["snapshot_id"] != snapshot_id or payload["workspace_id"] != workspace_id:
            raise SnapshotBaselineError("baseline is not bound to requested snapshot/workspace")
        try:
            baseline = _validate_baseline(payload["entries"], self.limits)
        except (ValueError, SnapshotError) as exc:
            raise SnapshotBaselineError("stored baseline entries are invalid") from exc
        if (list(baseline) != sorted(baseline) or isinstance(payload["files"], bool)
                or not isinstance(payload["files"], int) or payload["files"] != len(baseline)):
            raise SnapshotBaselineError("baseline entries or file count are not canonical")
        total = sum(item["size"] for item in baseline.values())
        if (isinstance(payload["bytes"], bool) or not isinstance(payload["bytes"], int)
                or payload["bytes"] != total):
            raise SnapshotBaselineError("baseline byte count mismatch")
        return {
            "snapshot_id": snapshot_id,
            "workspace_id": workspace_id,
            "files": len(baseline),
            "bytes": total,
            "entries": payload["entries"],
        }


    @staticmethod
    def _validate_task_id(task_id):
        if not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id):
            raise ValueError("task_id must be a trusted opaque identifier")
        return task_id

    def create_task_binding(self, task_id, snapshot_id, workspace_id):
        """Create a fresh immutable execution-generation binding for a task.

        Call once for each task execution start/restart, then persist the returned
        task_run_id in trusted orchestrator task state. A new call always creates
        a new run ID; old binding files are retained for audit, not reused.
        """
        if self._root_fd is None:
            raise SnapshotBaselineError("baseline store is closed")
        task_id = self._validate_task_id(task_id)
        baseline = self.load(snapshot_id, workspace_id)
        payload = {
            "schema_version": _SCHEMA_VERSION,
            "task_id": task_id,
            "task_run_id": secrets.token_hex(32),
            "snapshot_id": baseline["snapshot_id"],
            "workspace_id": baseline["workspace_id"],
        }
        encoded = _canonical(payload)
        envelope = _canonical({
            "payload": payload,
            "hmac_sha256": hmac.new(self._key, encoded, hashlib.sha256).hexdigest(),
        })
        name = "task-run-" + payload["task_run_id"] + ".json"
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=self._root_fd)
        try:
            _write_all(fd, envelope)
            os.fchmod(fd, 0o600)
            os.fsync(fd)
        except Exception:
            os.close(fd)
            try:
                os.unlink(name, dir_fd=self._root_fd)
                os.fsync(self._root_fd)
            except OSError:
                pass
            raise
        os.close(fd)
        os.fsync(self._root_fd)
        return dict(payload)

    def load_task_binding(self, task_run_id, task_id, *, expected_task_run_id):
        """Load only the run binding named by the current trusted task record."""
        if self._root_fd is None:
            raise SnapshotBaselineError("baseline store is closed")
        if not isinstance(task_run_id, str) or not _ID.fullmatch(task_run_id):
            raise ValueError("invalid task_run_id")
        if not isinstance(expected_task_run_id, str) or not _ID.fullmatch(expected_task_run_id):
            raise ValueError("expected_task_run_id must come from trusted task state")
        if task_run_id != expected_task_run_id:
            raise SnapshotBaselineError("task run is stale or does not match current trusted task state")
        task_id = self._validate_task_id(task_id)
        raw = self._read_file("task-run-" + task_run_id + ".json",
                              _MAX_RECORD_BYTES, "task binding")
        try:
            envelope = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise SnapshotBaselineError("invalid task binding encoding") from exc
        if not isinstance(envelope, dict) or set(envelope) != {"payload", "hmac_sha256"}:
            raise SnapshotBaselineError("malformed task binding envelope")
        payload, signature = envelope["payload"], envelope["hmac_sha256"]
        if (not isinstance(payload, dict) or set(payload) != {
                "schema_version", "task_id", "task_run_id", "snapshot_id", "workspace_id"}
                or isinstance(payload.get("schema_version"), bool)
                or payload.get("schema_version") != _SCHEMA_VERSION
                or not isinstance(signature, str) or not re.fullmatch(r"[0-9a-f]{64}", signature)):
            raise SnapshotBaselineError("malformed task binding")
        expected = hmac.new(self._key, _canonical(payload), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise SnapshotBaselineError("task binding integrity check failed")
        if payload["task_run_id"] != task_run_id or payload["task_id"] != task_id:
            raise SnapshotBaselineError("task binding does not match trusted task identity")
        self.load(payload["snapshot_id"], payload["workspace_id"])
        return dict(payload)
