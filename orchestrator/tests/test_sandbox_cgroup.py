"""Tests for fail-closed delegated cgroup-v2 sandbox resource limits."""
import os
from pathlib import Path
import tempfile
from unittest import mock
import unittest
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sandbox_cgroup import SandboxCgroup, SandboxCgroupError


class TestSandboxCgroup(unittest.TestCase):
    def test_requires_delegated_controllers(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "cgroup.controllers").write_text("cpu memory pids")
            (root / "cgroup.subtree_control").write_text("cpu memory")
            with self.assertRaises(SandboxCgroupError):
                SandboxCgroup.create(root, memory_limit_bytes=1024)

    def test_applies_limits_attaches_and_cleans_up_process_tree(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "cgroup.controllers").write_text("cpu memory pids")
            (root / "cgroup.subtree_control").write_text("cpu memory pids")
            real_mkdtemp = tempfile.mkdtemp

            def fake_mkdtemp(*, prefix, dir):
                path = Path(real_mkdtemp(prefix=prefix, dir=dir))
                for name, value in {
                    "memory.max": "",
                    "memory.swap.max": "",
                    "memory.oom.group": "",
                    "cpu.max": "",
                    "pids.max": "",
                    "cgroup.procs": "",
                    "cgroup.kill": "",
                    "cgroup.events": "populated 0\\n",
                }.items():
                    (path / name).write_text(value)
                return str(path)

            with mock.patch("sandbox_cgroup.tempfile.mkdtemp", side_effect=fake_mkdtemp):
                cgroup = SandboxCgroup.create(root, memory_limit_bytes=4096)
            self.assertEqual((cgroup.path / "memory.max").read_text(), "4096")
            self.assertEqual((cgroup.path / "memory.swap.max").read_text(), "0")
            self.assertEqual((cgroup.path / "memory.oom.group").read_text(), "1")
            self.assertEqual((cgroup.path / "cpu.max").read_text(), "100000 100000")
            self.assertEqual((cgroup.path / "pids.max").read_text(), "32")
            with mock.patch("sandbox_cgroup.os.getpid", return_value=12345):
                cgroup.attach_current_process()
            self.assertEqual((cgroup.path / "cgroup.procs").read_text(), "12345")
            removed = []

            def fake_rmdir(path):
                for child in path.iterdir():
                    child.unlink()
                os.rmdir(path)
                removed.append(path)

            with mock.patch.object(Path, "rmdir", fake_rmdir):
                cgroup.cleanup()
            self.assertEqual((cgroup.path.exists()), False)
            self.assertEqual(len(removed), 1)


if __name__ == "__main__":
    unittest.main()
