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

    def test_manifest_verifies_digest_architecture_and_runtime(self):
        import hashlib
        import json
        with tempfile.TemporaryDirectory() as td:
            root = self.make_root(td)
            artifact = Path(td) / "image.tar"
            artifact.write_bytes(b"trusted image fixture")
            manifest = Path(td) / "manifest.json"
            manifest.write_text(json.dumps({
                "manifest_version": 1,
                "image_id": "goober-python-fixture-v1",
                "architecture": "test-arch",
                "artifact_sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(),
                "runtime_executables": ["/usr/bin/python3"],
            }))
            with mock.patch.object(S.shutil, "which", return_value="/usr/bin/bwrap"):
                report = S.validate_sandbox_manifest(manifest, artifact, root, host_arch="test-arch")
            self.assertTrue(report["ready"], report["errors"])
            self.assertTrue(report["artifact_digest_verified"])

    def test_manifest_rejects_digest_and_architecture_mismatch(self):
        import json
        with tempfile.TemporaryDirectory() as td:
            root = self.make_root(td)
            artifact = Path(td) / "image.tar"
            artifact.write_bytes(b"image")
            manifest = Path(td) / "manifest.json"
            manifest.write_text(json.dumps({
                "manifest_version": 1, "image_id": "fixture", "architecture": "wrong",
                "artifact_sha256": "0" * 64, "runtime_executables": ["/usr/bin/python3"],
            }))
            with mock.patch.object(S.shutil, "which", return_value="/usr/bin/bwrap"):
                report = S.validate_sandbox_manifest(manifest, artifact, root, host_arch="test-arch")
            self.assertFalse(report["ready"])
            self.assertIn("architecture_mismatch", report["errors"])
            self.assertIn("artifact_digest_mismatch", report["errors"])

    def test_manifest_rejects_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as td:
            root = self.make_root(td)
            artifact = Path(td) / "image.tar"
            artifact.write_bytes(b"image")
            manifest = Path(td) / "manifest.json"
            manifest.write_text('{"manifest_version":1,"manifest_version":1}')
            with mock.patch.object(S.shutil, "which", return_value="/usr/bin/bwrap"):
                report = S.validate_sandbox_manifest(manifest, artifact, root, host_arch="test-arch")
            self.assertFalse(report["ready"])
            self.assertEqual(report["errors"], ["manifest_invalid_json"])

    def test_rejects_runtime_path_with_symlinked_parent(self):
        with tempfile.TemporaryDirectory() as td:
            root = self.make_root(td)
            real_bin = root / "usr" / "bin"
            real_bin.rename(root / "usr" / "real-bin")
            (root / "usr" / "bin").symlink_to(root / "usr" / "real-bin")
            with mock.patch.object(S.shutil, "which", return_value="/usr/bin/bwrap"):
                report = S.validate_sandbox_image(root)
            self.assertFalse(report["ready"])
            self.assertIn("missing_or_non_executable:/usr/bin/python3", report["errors"])


if __name__ == "__main__":
    unittest.main()
