"""Read-only readiness checks for a pre-provisioned benchmark sandbox image.

This validates image structure and required runtime entry points only. It does not
prove that an image is trustworthy, that dynamic libraries resolve, or that the
host kernel/bubblewrap configuration provides a complete security boundary.
"""
import os
import shutil
from pathlib import Path

DEFAULT_RUNTIME_EXECUTABLES = ("/usr/bin/python3",)


def _is_executable_without_symlink_components(root, executable):
    """Reject symlinks in every component so host path resolution cannot escape rootfs."""
    current = root
    for component in Path(executable).parts[1:]:
        current = current / component
        try:
            if current.is_symlink():
                return False
        except OSError:
            return False
    return current.is_file() and os.access(current, os.X_OK)


def validate_sandbox_image(rootfs, *, required_executables=DEFAULT_RUNTIME_EXECUTABLES,
                           require_bubblewrap=True):
    """Return a stable readiness report; never build, modify, or execute the image."""
    errors = []
    checked = []
    raw_root = Path(rootfs)
    bubblewrap_available = bool(shutil.which("bwrap"))

    if raw_root.is_symlink() or not raw_root.is_dir():
        return {"ready": False, "errors": ["rootfs_not_real_directory"],
                "checked_executables": [], "bubblewrap_available": bubblewrap_available}

    root = raw_root.resolve()
    for mountpoint in ("proc", "dev"):
        target = root / mountpoint
        checked.append("/" + mountpoint)
        if target.is_symlink() or not target.is_dir():
            errors.append("missing_or_invalid_mountpoint:/" + mountpoint)

    if not isinstance(required_executables, (list, tuple)) or not required_executables:
        errors.append("invalid_required_executables")
        required_executables = ()

    for executable in required_executables:
        if (not isinstance(executable, str) or not executable.startswith("/")
                or executable.startswith("//") or "\x00" in executable
                or ".." in Path(executable).parts):
            errors.append("invalid_executable_path")
            continue
        checked.append(executable)
        if not _is_executable_without_symlink_components(root, executable):
            errors.append("missing_or_non_executable:" + executable)

    if require_bubblewrap and not bubblewrap_available:
        errors.append("bubblewrap_unavailable")

    return {"ready": not errors, "errors": errors,
            "checked_executables": checked,
            "bubblewrap_available": bubblewrap_available}

# Manifest validation is separate from provisioning: operators create and pin
# immutable image archives through a trusted, reproducible build process.
import hashlib
import json
import platform
import re

MAX_MANIFEST_BYTES = 64 * 1024
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_IMAGE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate manifest key")
        result[key] = value
    return result


def _sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_sandbox_manifest(manifest_path, artifact_path, rootfs, *,
                              host_arch=None, require_bubblewrap=True):
    """Verify a v1 manifest, archive digest, architecture, and extracted rootfs.

    This function is read-only. It does not fetch, unpack, execute, or mutate
    the artifact or root filesystem.
    """
    errors = []
    manifest_file = Path(manifest_path)
    artifact_file = Path(artifact_path)
    if manifest_file.is_symlink() or not manifest_file.is_file():
        return {"ready": False, "errors": ["manifest_not_regular_file"]}
    try:
        if manifest_file.stat().st_size > MAX_MANIFEST_BYTES:
            return {"ready": False, "errors": ["manifest_too_large"]}
        manifest = json.loads(
            manifest_file.read_text(encoding="utf-8"),
            object_pairs_hook=_reject_duplicate_keys,
        )
    except (OSError, UnicodeError, ValueError):
        return {"ready": False, "errors": ["manifest_invalid_json"]}
    if not isinstance(manifest, dict):
        return {"ready": False, "errors": ["manifest_invalid_shape"]}

    required = {
        "manifest_version", "image_id", "architecture",
        "artifact_sha256", "runtime_executables",
    }
    if set(manifest) != required:
        errors.append("manifest_fields_mismatch")
    if type(manifest.get("manifest_version")) is not int or manifest.get("manifest_version") != 1:
        errors.append("unsupported_manifest_version")
    image_id = manifest.get("image_id")
    if not isinstance(image_id, str) or not _IMAGE_ID_RE.fullmatch(image_id):
        errors.append("invalid_image_id")

    architecture = manifest.get("architecture")
    expected_arch = host_arch or platform.machine().lower()
    if not isinstance(architecture, str) or architecture.lower() != expected_arch.lower():
        errors.append("architecture_mismatch")

    expected_digest = manifest.get("artifact_sha256")
    digest_verified = False
    if not isinstance(expected_digest, str) or not _SHA256_RE.fullmatch(expected_digest):
        errors.append("invalid_artifact_digest")
    elif artifact_file.is_symlink() or not artifact_file.is_file():
        errors.append("artifact_not_regular_file")
    else:
        try:
            digest_verified = _sha256_file(artifact_file) == expected_digest
            if not digest_verified:
                errors.append("artifact_digest_mismatch")
        except OSError:
            errors.append("artifact_unreadable")

    executables = manifest.get("runtime_executables")
    valid_executables = (
        isinstance(executables, list)
        and bool(executables)
        and all(isinstance(item, str) for item in executables)
        and len(set(executables)) == len(executables)
    )
    if not valid_executables:
        errors.append("invalid_runtime_executables")
        executables = ()

    image_report = validate_sandbox_image(
        rootfs,
        required_executables=executables,
        require_bubblewrap=require_bubblewrap,
    )
    errors.extend(image_report["errors"])
    return {
        "ready": not errors,
        "errors": errors,
        "image_id": image_id if isinstance(image_id, str) else None,
        "architecture": architecture if isinstance(architecture, str) else None,
        "artifact_digest_verified": digest_verified,
        "runtime_executables": list(executables) if valid_executables else [],
        "image_readiness": image_report,
    }
