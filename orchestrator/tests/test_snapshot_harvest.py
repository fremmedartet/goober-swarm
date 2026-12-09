"""Adversarial tests for read-only snapshot change planning."""
import hashlib
import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from repo_snapshot import SnapshotError
from snapshot_harvest import plan_snapshot_changes


def entry(path, data, executable=False):
    return {"path": path, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "executable": executable}


class TestSnapshotHarvestPlanner(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.snapshot = self.base / "snapshot"
        self.snapshot.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def plan(self, baseline=(), **kwargs):
        return plan_snapshot_changes(self.snapshot, list(baseline), **kwargs)

    def test_classifies_add_update_delete_and_sorts_deterministically(self):
        (self.snapshot / "new.txt").write_bytes(b"new")
        (self.snapshot / "changed.txt").write_bytes(b"after")
        baseline = [entry("gone.txt", b"gone"), entry("changed.txt", b"before")]
        result = self.plan(baseline)
        self.assertEqual([x["action"] for x in result["plan"]], ["update", "delete", "add"])
        self.assertEqual([x["path"] for x in result["plan"]],
                         ["changed.txt", "gone.txt", "new.txt"])
        self.assertEqual(result["changed_files"], 3)
        self.assertEqual(result["bytes"], len(b"new") + len(b"after"))

    def test_unchanged_tree_produces_empty_plan(self):
        (self.snapshot / "same.txt").write_bytes(b"same")
        result = self.plan([entry("same.txt", b"same")])
        self.assertEqual(result["plan"], [])
        self.assertEqual(result["status"], "planned")

    def test_executable_bit_change_is_an_update(self):
        path = self.snapshot / "run.sh"
        path.write_bytes(b"echo ok")
        path.chmod(0o700)
        result = self.plan([entry("run.sh", b"echo ok", executable=False)])
        self.assertEqual(result["plan"][0]["action"], "update")
        self.assertTrue(result["plan"][0]["executable"])

    def test_nested_addition(self):
        nested = self.snapshot / "src"
        nested.mkdir()
        (nested / "app.py").write_text("print('ok')")
        result = self.plan()
        self.assertEqual(result["plan"][0]["path"], "src/app.py")
        self.assertEqual(result["plan"][0]["action"], "add")

    def test_rejects_symlink_and_does_not_follow_it(self):
        outside = self.base / "outside"
        outside.write_text("secret")
        (self.snapshot / "link").symlink_to(outside)
        with self.assertRaisesRegex(SnapshotError, "symbolic"):
            self.plan()

    def test_rejects_hard_link(self):
        path = self.snapshot / "one"
        path.write_text("shared")
        os.link(path, self.snapshot / "two")
        with self.assertRaisesRegex(SnapshotError, "multiply-linked"):
            self.plan()

    def test_rejects_special_files(self):
        os.mkfifo(self.snapshot / "pipe")
        with self.assertRaisesRegex(SnapshotError, "special"):
            self.plan()

    def test_rejects_socket(self):
        server = socket.socket(socket.AF_UNIX)
        try:
            server.bind(str(self.snapshot / "socket"))
            with self.assertRaisesRegex(SnapshotError, "special"):
                self.plan()
        finally:
            server.close()

    def test_rejects_excluded_paths_in_snapshot(self):
        (self.snapshot / ".env.production").write_text("secret")
        with self.assertRaisesRegex(SnapshotError, "excluded"):
            self.plan()

    def test_rejects_traversal_and_ambiguous_baseline_paths(self):
        for path in ("../escape", "/absolute", "a//b", "a/./b", "a/../b", "a\\b", ".git/config"):
            with self.subTest(path=path):
                with self.assertRaises((ValueError, SnapshotError)):
                    self.plan([entry(path, b"x")])

    def test_rejects_duplicate_and_malformed_baseline_entries(self):
        item = entry("a", b"x")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.plan([item, item])
        with self.assertRaises(ValueError):
            self.plan([{"path": "a", "size": 1, "sha256": "bad", "executable": False}])
        with self.assertRaises(ValueError):
            self.plan([entry("a", b"x") | {"size": True}])

    def test_rejects_symlink_root(self):
        alias = self.base / "alias"
        alias.symlink_to(self.snapshot, target_is_directory=True)
        with self.assertRaises((OSError, SnapshotError)):
            plan_snapshot_changes(alias, [])

    def test_enforces_file_size_count_total_depth_and_path_limits(self):
        (self.snapshot / "a").write_bytes(b"aa")
        (self.snapshot / "b").write_bytes(b"bb")
        with self.assertRaisesRegex(SnapshotError, "file size"):
            self.plan(limits={"max_file_bytes": 1})
        with self.assertRaisesRegex(SnapshotError, "file count"):
            self.plan(limits={"max_files": 1})
        with self.assertRaisesRegex(SnapshotError, "total"):
            self.plan(limits={"max_total_bytes": 3})
        nested = self.snapshot / "deep"
        nested.mkdir()
        (nested / "file").write_text("x")
        with self.assertRaisesRegex(SnapshotError, "depth"):
            self.plan(limits={"max_depth": 1})
        with self.assertRaisesRegex(SnapshotError, "path length"):
            self.plan(limits={"max_path_bytes": 2})

    def test_bounds_baseline_count_and_size(self):
        with self.assertRaisesRegex(ValueError, "file count"):
            self.plan([entry("a", b"a"), entry("b", b"b")], limits={"max_files": 1})
        with self.assertRaisesRegex(ValueError, "file exceeds"):
            self.plan([entry("a", b"aa")], limits={"max_file_bytes": 1})
        with self.assertRaisesRegex(ValueError, "total size"):
            self.plan([entry("a", b"aa"), entry("b", b"bb")],
                      limits={"max_total_bytes": 3})

    def test_rejects_invalid_limit_configuration(self):
        with self.assertRaises(ValueError):
            self.plan(limits={"max_files": True})
        with self.assertRaises(ValueError):
            self.plan(limits={"unbounded": 10})


if __name__ == "__main__":
    unittest.main()
