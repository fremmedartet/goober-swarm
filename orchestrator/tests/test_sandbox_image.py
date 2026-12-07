"""Tests for read-only sandbox image readiness validation."""
import sys
import tempfile
from pathlib import Path
from unittest import mock
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sandbox_image as S  # noqa: E402


class TestSandboxImageValidation(unittest.TestCase):
    def make_root(self, base):
        root = Path(base) / "root"
        root.mkdir()
        (root / "proc").mkdir()
        (root / "dev").mkdir()
        executable = root / "usr" / "bin" / "python3"
        executable.parent.mkdir(parents=True)
        executable.write_text("#!/bin/sh\nexit 0\n")
        executable.chmod(0o755)
        return root

    def test_ready_image_reports_structural_readiness(self):
        with tempfile.TemporaryDirectory() as td:
            root = self.make_root(td)
            with mock.patch.object(S.shutil, "which", return_value="/usr/bin/bwrap"):
                report = S.validate_sandbox_image(root)
            self.assertTrue(report["ready"])
            self.assertEqual(report["checked_executables"], ["/proc", "/dev", "/usr/bin/python3"])
            self.assertTrue(report["bubblewrap_available"])

    def test_missing_runtime_and_bubblewrap_fail_closed(self):
        with tempfile.TemporaryDirectory() as td:
            root = self.make_root(td)
            (root / "usr/bin/python3").unlink()
            with mock.patch.object(S.shutil, "which", return_value=None):
                report = S.validate_sandbox_image(root)
            self.assertFalse(report["ready"])
            self.assertIn("missing_or_non_executable:/usr/bin/python3", report["errors"])
            self.assertIn("bubblewrap_unavailable", report["errors"])

    def test_rejects_symlinked_rootfs_and_mountpoints(self):
        with tempfile.TemporaryDirectory() as td:
            root = self.make_root(td)
            (root / "proc").rmdir()
            (root / "proc").symlink_to(Path(td))
            with mock.patch.object(S.shutil, "which", return_value="/usr/bin/bwrap"):
                report = S.validate_sandbox_image(root)
            self.assertFalse(report["ready"])
            self.assertIn("missing_or_invalid_mountpoint:/proc", report["errors"])
            alias = Path(td) / "alias"
            alias.symlink_to(root)
            self.assertFalse(S.validate_sandbox_image(alias)["ready"])

    def test_rejects_unsafe_executable_paths(self):
        with tempfile.TemporaryDirectory() as td:
            root = self.make_root(td)
            with mock.patch.object(S.shutil, "which", return_value="/usr/bin/bwrap"):
                report = S.validate_sandbox_image(root, required_executables=("../host/python",))
            self.assertFalse(report["ready"])
            self.assertIn("invalid_executable_path", report["errors"])


if __name__ == "__main__":
    unittest.main()
