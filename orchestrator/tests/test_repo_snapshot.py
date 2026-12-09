"""Adversarial tests for repository snapshot copying."""
import os
import socket
import stat
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import repo_snapshot
from repo_snapshot import SnapshotError, snapshot_repository


class TestRepositorySnapshot(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.source = self.base / "repo"
        self.parent = self.base / "snapshots"
        self.source.mkdir()
        self.parent.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def test_copies_files_with_private_modes_and_manifest(self):
        (self.source / "src").mkdir()
        (self.source / "src" / "app.py").write_text("print('ok')\n")
        executable = self.source / "run.sh"
        executable.write_text("#!/bin/sh\n")
        executable.chmod(0o755)
        result = snapshot_repository(self.source, self.parent)
        dest = Path(result["path"])
        self.assertEqual((dest / "src" / "app.py").read_text(), "print('ok')\n")
        self.assertEqual(stat.S_IMODE((dest / "src").stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((dest / "src" / "app.py").stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((dest / "run.sh").stat().st_mode), 0o700)
        self.assertEqual(result["files"], 2)
        self.assertEqual(result["bytes"], len("print('ok')\n") + len("#!/bin/sh\n"))
        self.assertEqual([x["path"] for x in result["entries"]], ["run.sh", "src/app.py"])

    def test_excludes_git_and_secret_paths(self):
        for name in (".git", ".goober", ".ssh", ".GIT", ".AWS"):
            (self.source / name).mkdir()
            (self.source / name / "secret").write_text("secret")
        for name in (".env", ".env.production", ".ENV", ".ENV.production", ".goober_swarm.db", ".netrc", ".npmrc"):
            (self.source / name).write_text("secret")
        (self.source / "safe.txt").write_text("safe")
        result = snapshot_repository(self.source, self.parent)
        self.assertEqual([x["path"] for x in result["entries"]], ["safe.txt"])

    def test_rejects_file_symlink_and_cleans_partial_snapshot(self):
        (self.source / "a.txt").write_text("a")
        outside = self.base / "outside"
        outside.write_text("do not copy")
        (self.source / "z-link").symlink_to(outside)
        with self.assertRaises(SnapshotError):
            snapshot_repository(self.source, self.parent)
        self.assertEqual(list(self.parent.iterdir()), [])

    def test_rejects_directory_symlink(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "secret").write_text("secret")
        (self.source / "linked-dir").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(SnapshotError):
            snapshot_repository(self.source, self.parent)

    def test_rejects_hard_link(self):
        file = self.source / "shared"
        file.write_text("shared")
        os.link(file, self.source / "second-name")
        with self.assertRaisesRegex(SnapshotError, "multiply-linked"):
            snapshot_repository(self.source, self.parent)

    def test_rejects_fifo(self):
        os.mkfifo(self.source / "pipe")
        with self.assertRaisesRegex(SnapshotError, "special"):
            snapshot_repository(self.source, self.parent)

    def test_rejects_unix_socket(self):
        path = self.source / "socket"
        server = socket.socket(socket.AF_UNIX)
        try:
            server.bind(str(path))
            with self.assertRaisesRegex(SnapshotError, "special"):
                snapshot_repository(self.source, self.parent)
        finally:
            server.close()

    def test_enforces_file_count_and_file_size_limits(self):
        (self.source / "a").write_text("a")
        (self.source / "b").write_text("bb")
        with self.assertRaisesRegex(SnapshotError, "file count"):
            snapshot_repository(self.source, self.parent, limits={"max_files": 1})
        self.assertEqual(list(self.parent.iterdir()), [])
        with self.assertRaisesRegex(SnapshotError, "file size"):
            snapshot_repository(self.source, self.parent, limits={"max_file_bytes": 1})

    def test_enforces_total_bytes_depth_and_path_limits(self):
        (self.source / "a").write_text("aa")
        (self.source / "b").write_text("bb")
        with self.assertRaisesRegex(SnapshotError, "total"):
            snapshot_repository(self.source, self.parent, limits={"max_total_bytes": 3})
        nested = self.source / "one" / "two"
        nested.mkdir(parents=True)
        (nested / "f").write_text("x")
        with self.assertRaisesRegex(SnapshotError, "depth"):
            snapshot_repository(self.source, self.parent, limits={"max_depth": 1})
        with self.assertRaisesRegex(SnapshotError, "path length"):
            snapshot_repository(self.source, self.parent, limits={"max_path_bytes": 1})

    def test_rejects_symlink_source_root(self):
        alias = self.base / "alias"
        alias.symlink_to(self.source, target_is_directory=True)
        with self.assertRaises((OSError, SnapshotError)):
            snapshot_repository(alias, self.parent)

    def test_rejects_symlink_destination_parent(self):
        alias = self.base / "parent-alias"
        alias.symlink_to(self.parent, target_is_directory=True)
        with self.assertRaises((OSError, SnapshotError)):
            snapshot_repository(self.source, alias)

    def test_rejects_source_root_replaced_between_lstat_and_open(self):
        alternate = self.base / "alternate"
        alternate.mkdir()
        real_open = os.open

        def swapped_open(path, flags, *args, **kwargs):
            if Path(path) == self.source:
                return real_open(alternate, flags, *args, **kwargs)
            return real_open(path, flags, *args, **kwargs)

        with mock.patch.object(repo_snapshot.os, "open", side_effect=swapped_open):
            with self.assertRaisesRegex(SnapshotError, "root changed while opening"):
                snapshot_repository(self.source, self.parent)
        self.assertEqual(list(self.parent.iterdir()), [])

    def test_excludes_private_key_material_and_service_account_files(self):
        for name in ("deploy.pem", "private.key", "backup.p12", "backup.pfx",
                     "id_rsa", "id_ed25519", "service-account-prod.json"):
            (self.source / name).write_text("private material")
        (self.source / "ordinary.json").write_text("{}")
        result = snapshot_repository(self.source, self.parent)
        self.assertEqual([x["path"] for x in result["entries"]], ["ordinary.json"])

    def test_rejects_unknown_or_invalid_limits(self):
        with self.assertRaises(ValueError):
            snapshot_repository(self.source, self.parent, limits={"unbounded": 1})
        with self.assertRaises(ValueError):
            snapshot_repository(self.source, self.parent, limits={"max_files": True})


if __name__ == "__main__":
    unittest.main()
