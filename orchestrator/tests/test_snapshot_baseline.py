"""Adversarial tests for immutable snapshot baseline persistence."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from repo_snapshot import SnapshotError
from snapshot_baseline import SnapshotBaselineError, SnapshotBaselineStore


def item(path, data, executable=False):
    import hashlib
    return {"path": path, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "executable": executable}


class SnapshotBaselineStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "baseline-store"

    def tearDown(self):
        self.temp.cleanup()

    def test_round_trip_is_sorted_and_bound_to_snapshot_and_workspace(self):
        entries = [item("z.txt", b"z"), item("a.txt", b"aa")]
        with SnapshotBaselineStore(self.root) as store:
            snapshot_id = store.create("repo:primary", entries)
            loaded = store.load(snapshot_id, "repo:primary")
        self.assertEqual(len(snapshot_id), 64)
        self.assertEqual([x["path"] for x in loaded["entries"]], ["a.txt", "z.txt"])
        self.assertEqual(loaded["files"], 2)
        self.assertEqual(loaded["bytes"], 3)
        self.assertEqual(loaded["snapshot_id"], snapshot_id)
        with SnapshotBaselineStore(self.root) as store:
            with self.assertRaisesRegex(SnapshotBaselineError, "snapshot/workspace"):
                store.load(snapshot_id, "repo:other")

    def test_ids_are_unique_and_records_are_immutable(self):
        with SnapshotBaselineStore(self.root) as store:
            first = store.create("repo", [item("a", b"one")])
            second = store.create("repo", [item("a", b"two")])
            self.assertNotEqual(first, second)
            self.assertEqual(store.load(first, "repo")["entries"][0]["sha256"],
                             item("a", b"one")["sha256"])
            self.assertEqual(store.load(second, "repo")["entries"][0]["sha256"],
                             item("a", b"two")["sha256"])
            self.assertEqual(len(list(self.root.glob("*.json"))), 2)

    def test_record_tampering_is_detected(self):
        with SnapshotBaselineStore(self.root) as store:
            snapshot_id = store.create("repo", [item("a", b"original")])
        record = self.root / (snapshot_id + ".json")
        envelope = json.loads(record.read_text())
        envelope["payload"]["entries"][0]["size"] += 1
        record.write_text(json.dumps(envelope))
        with SnapshotBaselineStore(self.root) as store:
            with self.assertRaisesRegex(SnapshotBaselineError, "integrity"):
                store.load(snapshot_id, "repo")

    def test_symlink_record_is_rejected(self):
        with SnapshotBaselineStore(self.root) as store:
            snapshot_id = store.create("repo", [])
        record = self.root / (snapshot_id + ".json")
        record.unlink()
        outside = Path(self.temp.name) / "outside"
        outside.write_text("{}")
        record.symlink_to(outside)
        with SnapshotBaselineStore(self.root) as store:
            with self.assertRaises(OSError):
                store.load(snapshot_id, "repo")

    def test_rejects_bad_ids_workspace_ids_and_baselines(self):
        with SnapshotBaselineStore(self.root) as store:
            for bad_id in ("../escape", "A" * 64, "0" * 63):
                with self.subTest(snapshot_id=bad_id):
                    with self.assertRaises(ValueError):
                        store.load(bad_id, "repo")
            for bad_workspace in ("", "../repo", "repo/name", "repo name"):
                with self.subTest(workspace_id=bad_workspace):
                    with self.assertRaises(ValueError):
                        store.create(bad_workspace, [])
            with self.assertRaises((ValueError, SnapshotError)):
                store.create("repo", [item("../escape", b"x")])

    def test_task_binding_rotates_on_restart_and_rejects_stale_run(self):
        with SnapshotBaselineStore(self.root) as store:
            snapshot_id = store.create("repo:primary", [item("a", b"baseline")])
            first = store.create_task_binding("task-123", snapshot_id, "repo:primary")
            loaded = store.load_task_binding(first["task_run_id"], "task-123", expected_task_run_id=first["task_run_id"])
            self.assertEqual(loaded, first)
            second = store.create_task_binding("task-123", snapshot_id, "repo:primary")
            self.assertNotEqual(first["task_run_id"], second["task_run_id"])
            self.assertEqual(store.load_task_binding(second["task_run_id"], "task-123", expected_task_run_id=second["task_run_id"]), second)
            # Trusted task state now names the second run ID. The old, still-valid
            # immutable record cannot be replayed as the current execution.
            with self.assertRaisesRegex(SnapshotBaselineError, "stale"):
                store.load_task_binding(first["task_run_id"], "task-123",
                                        expected_task_run_id=second["task_run_id"])
            with self.assertRaisesRegex(SnapshotBaselineError, "trusted task identity"):
                store.load_task_binding(first["task_run_id"], "task-other",
                                        expected_task_run_id=first["task_run_id"])

    def test_task_binding_rejects_bad_ids_and_tampering(self):
        with SnapshotBaselineStore(self.root) as store:
            snapshot_id = store.create("repo:primary", [])
            for bad_task in ("", "../task", "task/name"):
                with self.assertRaises(ValueError):
                    store.create_task_binding(bad_task, snapshot_id, "repo:primary")
            binding = store.create_task_binding("task-123", snapshot_id, "repo:primary")
        path = self.root / ("task-run-" + binding["task_run_id"] + ".json")
        envelope = json.loads(path.read_text())
        envelope["payload"]["snapshot_id"] = "0" * 64
        path.write_text(json.dumps(envelope))
        with SnapshotBaselineStore(self.root) as store:
            with self.assertRaisesRegex(SnapshotBaselineError, "integrity"):
                store.load_task_binding(binding["task_run_id"], "task-123", expected_task_run_id=binding["task_run_id"])

    def test_rejects_non_private_store_directory(self):
        self.root.mkdir(mode=0o755)
        self.root.chmod(0o755)
        with self.assertRaises(SnapshotBaselineError):
            SnapshotBaselineStore(self.root)

    def test_rejects_hardlinked_record(self):
        with SnapshotBaselineStore(self.root) as store:
            snapshot_id = store.create("repo", [])
        record = self.root / (snapshot_id + ".json")
        os.link(record, self.root / "alias")
        with SnapshotBaselineStore(self.root) as store:
            with self.assertRaisesRegex(SnapshotBaselineError, "unsafe"):
                store.load(snapshot_id, "repo")


if __name__ == "__main__":
    unittest.main()
