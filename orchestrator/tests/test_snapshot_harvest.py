"""Adversarial tests for read-only snapshot change planning."""
import hashlib
import os
import socket
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from repo_snapshot import SnapshotError
from snapshot_harvest import plan_snapshot_changes, check_snapshot_plan_conflicts

TEST_SNAPSHOT_ID = "a" * 64
TEST_WORKSPACE_ID = "repo:test"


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
        entries = list(baseline)
        record = {"snapshot_id": TEST_SNAPSHOT_ID, "workspace_id": TEST_WORKSPACE_ID,
                  "files": len(entries), "bytes": sum(item["size"] for item in entries),
                  "entries": entries}
        return plan_snapshot_changes(
            self.snapshot, record, expected_snapshot_id=TEST_SNAPSHOT_ID,
            expected_workspace_id=TEST_WORKSPACE_ID, **kwargs)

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

    def test_rejects_file_directory_transitions_in_both_directions(self):
        (self.snapshot / "config").mkdir()
        (self.snapshot / "config" / "app.yml").write_text("nested")
        with self.assertRaisesRegex(SnapshotError, "file/directory path transition"):
            self.plan([entry("config", b"old file")])

        (self.snapshot / "config" / "app.yml").unlink()
        (self.snapshot / "config").rmdir()
        (self.snapshot / "config").write_text("new file")
        with self.assertRaisesRegex(SnapshotError, "file/directory path transition"):
            self.plan([entry("config/app.yml", b"old nested file")])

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

    def test_rejects_baseline_file_and_descendant_paths_in_either_order(self):
        parent = entry("config", b"file")
        child = entry("config/app.yml", b"nested")
        for entries in ([parent, child], [child, parent]):
            with self.subTest(entries=[item["path"] for item in entries]):
                with self.assertRaisesRegex(ValueError, "file and descendant"):
                    self.plan(entries)

    def test_rejects_symlink_root(self):
        alias = self.base / "alias"
        alias.symlink_to(self.snapshot, target_is_directory=True)
        record = {"snapshot_id": TEST_SNAPSHOT_ID, "workspace_id": TEST_WORKSPACE_ID,
                  "files": 0, "bytes": 0, "entries": []}
        with self.assertRaises((OSError, SnapshotError)):
            plan_snapshot_changes(
                alias, record, expected_snapshot_id=TEST_SNAPSHOT_ID,
                expected_workspace_id=TEST_WORKSPACE_ID)

    def test_enforces_file_size_count_total_depth_and_path_limits(self):
        (self.snapshot / "a").write_bytes(b"aa")
        (self.snapshot / "b").write_bytes(b"bb")
        with self.assertRaisesRegex(SnapshotError, "file size"):
            self.plan(limits={"max_file_bytes": 1})
        with self.assertRaisesRegex(SnapshotError, "file count"):
            self.plan(limits={"max_files": 1})
        with self.assertRaisesRegex(SnapshotError, "total"):
            self.plan(limits={"max_total_bytes": 3})
        nested = self.snapshot / "deep" / "nested"
        nested.mkdir(parents=True)
        (nested / "file").write_text("x")
        with self.assertRaisesRegex(SnapshotError, "depth"):
            self.plan(limits={"max_depth": 1})
        with self.assertRaisesRegex(SnapshotError, "path length"):
            self.plan(limits={"max_path_bytes": 2})

    def test_accepts_directory_at_maximum_depth(self):
        nested = self.snapshot / "one"
        nested.mkdir()
        (nested / "file").write_text("x")
        result = self.plan(limits={"max_depth": 1})
        self.assertEqual(result["plan"][0]["path"], "one/file")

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


class TestSnapshotWorkspaceConflicts(unittest.TestCase):
    def test_parent_descriptor_duplication_failure_closes_child_fd(self):
        import snapshot_harvest

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "parent").mkdir()
            root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            root_stat = os.fstat(root_fd)
            real_dup = os.dup
            real_open = os.open
            dup_calls = 0
            opened_children = []

            def fail_second_dup(fd):
                nonlocal dup_calls
                dup_calls += 1
                if dup_calls == 2:
                    raise OSError("injected dup failure")
                return real_dup(fd)

            def track_open(path, flags, *args, **kwargs):
                fd = real_open(path, flags, *args, **kwargs)
                if path == "parent":
                    opened_children.append(fd)
                return fd

            try:
                with mock.patch("snapshot_harvest.os.dup", side_effect=fail_second_dup):
                    with mock.patch("snapshot_harvest.os.open", side_effect=track_open):
                        with self.assertRaisesRegex(OSError, "injected dup failure"):
                            snapshot_harvest._open_workspace_parent(root_fd, root_stat, "parent/file")
                self.assertEqual(len(opened_children), 1)
                with self.assertRaises(OSError):
                    os.fstat(opened_children[0])
            finally:
                os.close(root_fd)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()

    def tearDown(self):
        self.temp.cleanup()

    def make_plan(self, action, path, old=None, new=None):
        item = {"action": action, "path": path,
                "baseline_sha256": old["sha256"] if old else None,
                "snapshot_sha256": new["sha256"] if new else None,
                "size": new["size"] if new else None,
                "executable": new["executable"] if new else None}
        return {"status": "planned", "snapshot_id": TEST_SNAPSHOT_ID,
                "workspace_id": TEST_WORKSPACE_ID,
                "files": 1 if action in ("add", "update") else 0,
                "bytes": new["size"] if new else 0,
                "changed_files": 1, "plan": [item]}

    def check(self, baseline, plan, *, expected_snapshot_id=TEST_SNAPSHOT_ID,
              expected_workspace_id=TEST_WORKSPACE_ID,
              baseline_snapshot_id=TEST_SNAPSHOT_ID,
              baseline_workspace_id=TEST_WORKSPACE_ID):
        entries = list(baseline)
        record = {"snapshot_id": baseline_snapshot_id, "workspace_id": baseline_workspace_id,
                  "files": len(entries), "bytes": sum(item["size"] for item in entries),
                  "entries": entries}
        return check_snapshot_plan_conflicts(
            self.root, record, plan, expected_snapshot_id=expected_snapshot_id,
            expected_workspace_id=expected_workspace_id)

    def test_unchanged_update_and_delete_targets_are_clear(self):
        old = entry("file.txt", b"baseline")
        (self.root / "file.txt").write_bytes(b"baseline")
        update = self.make_plan("update", "file.txt", old, entry("file.txt", b"changed"))
        delete = self.make_plan("delete", "file.txt", old)
        self.assertFalse(self.check([old], update)["results"][0]["conflict"])
        self.assertFalse(self.check([old], delete)["results"][0]["conflict"])

    def test_target_replaced_during_read_fails_closed(self):
        data = b"a" * (128 * 1024 + 16)
        path = self.root / "file.txt"
        path.write_bytes(data)
        old = entry("file.txt", data)
        plan = self.make_plan("update", "file.txt", old, entry("file.txt", b"task edit"))
        real_read = os.read
        replaced = False

        def replace_after_first_read(fd, size):
            nonlocal replaced
            block = real_read(fd, size)
            if block and not replaced:
                replaced = True
                path.unlink()
                path.write_bytes(data)
            return block

        with mock.patch("snapshot_harvest.os.read", side_effect=replace_after_first_read):
            with self.assertRaisesRegex(SnapshotError, "workspace target (changed while reading|was replaced during conflict check)"):
                self.check([old], plan)
        self.assertTrue(replaced)

    def test_parent_replaced_during_read_fails_closed(self):
        data = b"b" * (128 * 1024 + 16)
        parent = self.root / "parent"
        parent.mkdir()
        (parent / "file.txt").write_bytes(data)
        old = entry("parent/file.txt", data)
        plan = self.make_plan("update", "parent/file.txt", old,
                              entry("parent/file.txt", b"task edit"))
        real_read = os.read
        replaced = False

        def replace_parent_after_first_read(fd, size):
            nonlocal replaced
            block = real_read(fd, size)
            if block and not replaced:
                replaced = True
                parent.rename(self.root / "parent-old")
                parent.mkdir()
                (parent / "file.txt").write_bytes(data)
            return block

        with mock.patch("snapshot_harvest.os.read", side_effect=replace_parent_after_first_read):
            with self.assertRaisesRegex(SnapshotError, "workspace (parent replaced|root changed during conflict check)"):
                self.check([old], plan)
        self.assertTrue(replaced)

    def test_missing_parent_replacement_during_check_fails_closed(self):
        parent = self.root / "parent"
        parent.mkdir()
        new = entry("parent/missing/file", b"task data")
        plan = self.make_plan("add", "parent/missing/file", new=new)
        real_open_parent = __import__("snapshot_harvest")._open_workspace_parent
        replaced = False

        def replace_parent_after_missing(root_fd, root_stat, path):
            nonlocal replaced
            result = real_open_parent(root_fd, root_stat, path)
            if result[1] is None and not replaced:
                replaced = True
                parent.rename(self.root / "parent-old")
                parent.mkdir()
            return result

        with mock.patch("snapshot_harvest._open_workspace_parent",
                        side_effect=replace_parent_after_missing):
            with self.assertRaisesRegex(SnapshotError, "workspace (parent replaced|root changed during conflict check)"):
                self.check([], plan)
        self.assertTrue(replaced)

    def test_missing_parent_created_during_check_fails_closed(self):
        parent = self.root / "parent"
        parent.mkdir()
        new = entry("parent/missing/file", b"task data")
        plan = self.make_plan("add", "parent/missing/file", new=new)
        real_open_parent = __import__("snapshot_harvest")._open_workspace_parent
        appeared = False

        def create_missing_parent_after_observation(root_fd, root_stat, path):
            nonlocal appeared
            result = real_open_parent(root_fd, root_stat, path)
            if result[1] is None and not appeared:
                appeared = True
                (parent / "missing").mkdir()
            return result

        with mock.patch("snapshot_harvest._open_workspace_parent",
                        side_effect=create_missing_parent_after_observation):
            with self.assertRaisesRegex(SnapshotError, "workspace parent appeared"):
                self.check([], plan)
        self.assertTrue(appeared)

    def test_add_target_exists_is_conflict(self):
        (self.root / "new.txt").write_text("user data")
        new = entry("new.txt", b"task data")
        result = self.check([], self.make_plan("add", "new.txt", new=new))
        self.assertEqual(result["results"][0]["reason"], "target_exists")

    def test_add_with_missing_parent_is_clear(self):
        new = entry("nested/new.txt", b"task data")
        result = self.check([], self.make_plan("add", "nested/new.txt", new=new))
        self.assertFalse(result["results"][0]["conflict"])
        self.assertEqual(result["results"][0]["reason"], "parent_missing")

    def test_update_and_delete_changed_or_missing_targets_conflict(self):
        old = entry("file.txt", b"baseline")
        (self.root / "file.txt").write_bytes(b"user edit")
        update = self.make_plan("update", "file.txt", old, entry("file.txt", b"task edit"))
        delete = self.make_plan("delete", "file.txt", old)
        self.assertEqual(self.check([old], update)["results"][0]["reason"], "baseline_mismatch")
        self.assertTrue(self.check([old], delete)["results"][0]["conflict"])
        (self.root / "file.txt").unlink()
        self.assertEqual(self.check([old], delete)["results"][0]["reason"], "target_missing")

    def test_symlink_parent_fails_closed(self):
        outside = self.root.parent / (self.root.name + "-outside")
        outside.mkdir()
        try:
            (self.root / "parent").symlink_to(outside, target_is_directory=True)
            new = entry("parent/file", b"x")
            with self.assertRaises(SnapshotError):
                self.check([], self.make_plan("add", "parent/file", new=new))
        finally:
            outside.rmdir()

    def test_symlink_hardlink_and_special_targets_conflict(self):
        old = entry("target", b"baseline")
        outside = self.root.parent / (self.root.name + "-outside-file")
        outside.write_bytes(b"baseline")
        try:
            (self.root / "target").symlink_to(outside)
            plan = self.make_plan("update", "target", old, entry("target", b"new"))
            self.assertEqual(self.check([old], plan)["results"][0]["reason"],
                             "target_not_regular_single_link_file")
            (self.root / "target").unlink()
            (self.root / "target").write_bytes(b"baseline")
            os.link(self.root / "target", self.root / "alias")
            self.assertTrue(self.check([old], self.make_plan("delete", "target", old))["results"][0]["conflict"])
            (self.root / "target").unlink()
            (self.root / "alias").unlink()
            os.mkfifo(self.root / "target")
            self.assertTrue(self.check([old], self.make_plan("delete", "target", old))["results"][0]["conflict"])
        finally:
            outside.unlink(missing_ok=True)

    def test_rejects_forged_and_unsafe_plans(self):
        old = entry("file", b"baseline")
        forged = self.make_plan("delete", "file", old)
        forged["plan"][0]["baseline_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "forged"):
            self.check([old], forged)
        unsafe = self.make_plan("add", "../escape", new=entry("x", b"x"))
        with self.assertRaises((ValueError, SnapshotError)):
            self.check([], unsafe)

    def test_rejects_plan_counters_that_understate_changed_snapshot_content(self):
        new = entry("new", b"payload")
        plan = self.make_plan("add", "new", new=new)
        plan["files"] = 0
        with self.assertRaisesRegex(ValueError, "counters understate"):
            self.check([], plan)
        plan = self.make_plan("add", "new", new=new)
        plan["bytes"] = new["size"] - 1
        with self.assertRaisesRegex(ValueError, "counters understate"):
            self.check([], plan)

    def test_rejects_forged_plan_with_file_and_descendant_paths(self):
        def addition(path, data):
            item = entry(path, data)
            return {"action": "add", "path": path, "baseline_sha256": None,
                    "snapshot_sha256": item["sha256"], "size": item["size"],
                    "executable": item["executable"]}

        forged = {"status": "planned", "snapshot_id": TEST_SNAPSHOT_ID,
                  "workspace_id": TEST_WORKSPACE_ID, "files": 2, "bytes": 10,
                  "changed_files": 2,
                  "plan": [addition("config", b"file"),
                           addition("config/app.yml", b"nested")]}
        with self.assertRaisesRegex(ValueError, "file and descendant"):
            self.check([], forged)

    def test_planner_carries_snapshot_and_workspace_identity(self):
        snapshot = self.root / "snapshot"
        snapshot.mkdir()
        record = {"snapshot_id": TEST_SNAPSHOT_ID, "workspace_id": TEST_WORKSPACE_ID,
                  "files": 0, "bytes": 0, "entries": []}
        result = plan_snapshot_changes(
            snapshot, record, expected_snapshot_id=TEST_SNAPSHOT_ID,
            expected_workspace_id=TEST_WORKSPACE_ID)
        self.assertEqual(result["snapshot_id"], TEST_SNAPSHOT_ID)
        self.assertEqual(result["workspace_id"], TEST_WORKSPACE_ID)

    def test_checker_rejects_cross_snapshot_and_cross_workspace_plans(self):
        old = entry("file.txt", b"baseline")
        (self.root / "file.txt").write_bytes(b"baseline")
        plan = self.make_plan("delete", "file.txt", old)
        with self.assertRaisesRegex(SnapshotError, "identity"):
            self.check([old], plan, expected_snapshot_id="b" * 64,
                       baseline_snapshot_id="b" * 64)
        with self.assertRaisesRegex(SnapshotError, "identity"):
            self.check([old], plan, expected_workspace_id="repo:other",
                       baseline_workspace_id="repo:other")
        forged = dict(plan, snapshot_id="b" * 64)
        with self.assertRaisesRegex(SnapshotError, "identity"):
            self.check([old], forged)

    def test_checker_rejects_malformed_identity_metadata(self):
        with self.assertRaisesRegex(ValueError, "snapshot_id"):
            check_snapshot_plan_conflicts(
                self.root, {"snapshot_id": "bad", "workspace_id": TEST_WORKSPACE_ID,
                            "files": 0, "bytes": 0, "entries": []},
                self.make_plan("add", "new", new=entry("new", b"x")),
                expected_snapshot_id=TEST_SNAPSHOT_ID, expected_workspace_id=TEST_WORKSPACE_ID)

    def test_rejects_symlink_workspace_root(self):
        alias = self.root.parent / (self.root.name + "-alias")
        alias.symlink_to(self.root, target_is_directory=True)
        try:
            new = entry("x", b"x")
            record = {"snapshot_id": TEST_SNAPSHOT_ID, "workspace_id": TEST_WORKSPACE_ID,
                      "files": 0, "bytes": 0, "entries": []}
            with self.assertRaises((OSError, SnapshotError)):
                check_snapshot_plan_conflicts(
                    alias, record, self.make_plan("add", "x", new=new),
                    expected_snapshot_id=TEST_SNAPSHOT_ID,
                    expected_workspace_id=TEST_WORKSPACE_ID)
        finally:
            alias.unlink()


if __name__ == "__main__":
    unittest.main()
