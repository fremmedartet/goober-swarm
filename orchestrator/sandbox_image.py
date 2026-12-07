"""Read-only readiness checks for a pre-provisioned benchmark sandbox image.

This validates image structure and required runtime entry points only. It does not
prove that an image is trustworthy, that dynamic libraries resolve, or that the
host kernel/bubblewrap configuration provides a complete security boundary.
"""
import os
import shutil
from pathlib import Path

DEFAULT_RUNTIME_EXECUTABLES = ("/usr/bin/python3",)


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
        target = root / executable.lstrip("/")
        if target.is_symlink() or not target.is_file() or not os.access(target, os.X_OK):
            errors.append("missing_or_non_executable:" + executable)

    if require_bubblewrap and not bubblewrap_available:
        errors.append("bubblewrap_unavailable")

    return {"ready": not errors, "errors": errors,
            "checked_executables": checked,
            "bubblewrap_available": bubblewrap_available}
