"""Unit tests for the disposable-VM task identity validator."""
import sys
import inspect
import tempfile
from pathlib import Path
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import validate_task_identity_vm as V  # noqa: E402


class TestTaskIdentityVMValidation(unittest.TestCase):
    def test_probe_checks_protected_paths_procfs_and_cgroup_controls(self):
        for token in ('for suffix in ("environ", "fd", "mem")',
                      'for index, item in enumerate(config["protected"])',
                      "os.O_WRONLY", "os.O_CREAT", "denied_create_in_directory",
                      "operator_signal_permission", "sudo_unavailable",
                      "no_supplementary_groups"):
            self.assertIn(token, V.TASK_PROBE)
        self.assertIn("operator.pw_uid", inspect.getsource(V._start_operator_canary))
        self.assertIn('"operator_pid": canary.pid', inspect.getsource(V.validate))
        self.assertIn("canary.terminate()", inspect.getsource(V.validate))
        self.assertIn("select.select([process.stdout]", inspect.getsource(V._start_operator_canary))
        self.assertIn('process.stdout.readline() != b"ready\\n"', inspect.getsource(V._start_operator_canary))

    def test_probe_never_executes_task_supplied_commands(self):
        self.assertNotIn("shell=True", V.TASK_PROBE)
        self.assertIn('[sudo, "-n", "-l"]', V.TASK_PROBE)
        self.assertIn("stdin=subprocess.DEVNULL", V.TASK_PROBE)

    def test_protected_paths_must_exist_and_be_absolute(self):
        with tempfile.TemporaryDirectory() as root:
            existing = Path(root) / "existing"
            existing.mkdir()
            with self.assertRaises(RuntimeError):
                V._protected_paths(str(existing), str(Path(root) / "missing"), [],
                                   orchestrator_path=str(existing))

    def test_protected_paths_include_cgroup_write_controls(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            operator = base / "operator"
            mount = base / "mount"
            cgroup = base / "cgroup"
            operator.mkdir()
            mount.mkdir()
            cgroup.mkdir()
            (cgroup / "cgroup.procs").touch()
            (cgroup / "cgroup.subtree_control").touch()
            (cgroup / "cpu.max").touch()
            (cgroup / "memory.max").touch()
            (cgroup / "pids.max").touch()
            (cgroup / "memory.swap.max").touch()
            (cgroup / "cgroup.kill").touch()
            paths = V._protected_paths(str(operator), str(cgroup), [],
                                       orchestrator_path=str(mount))
            self.assertIn((str(cgroup / "cgroup.procs"), False, False), paths)
            self.assertIn((str(cgroup / "cgroup.subtree_control"), False, False), paths)
            self.assertIn((str(cgroup / "cpu.max"), False, False), paths)
            self.assertIn((str(cgroup / "memory.max"), False, False), paths)
            self.assertIn((str(cgroup / "pids.max"), False, False), paths)
            self.assertIn((str(cgroup / "memory.swap.max"), False, False), paths)
            self.assertIn((str(cgroup / "cgroup.kill"), False, False), paths)

    def test_protected_paths_reject_symlinked_parent_components(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            real = base / "real"
            real.mkdir()
            cgroup = base / "cgroup"
            cgroup.mkdir()
            (cgroup / "cgroup.procs").touch()
            (cgroup / "cgroup.subtree_control").touch()
            alias = base / "alias"
            alias.symlink_to(real, target_is_directory=True)
            with self.assertRaises(RuntimeError):
                V._protected_paths(str(alias / "operator"), str(cgroup), [],
                                   orchestrator_path=str(real))

    def test_locked_account_status_parser(self):
        completed = mock.Mock(returncode=0, stdout="goober-task L 2026-12-09 0 99999 7 -1\n")
        with mock.patch.object(V.subprocess, "run", return_value=completed):
            self.assertEqual(V._account_status("goober-task"), "L")

    def test_password_status_parser_rejects_unexpected_user(self):
        completed = mock.Mock(returncode=0, stdout="other L 2026-12-09 0 99999 7 -1\n")
        with mock.patch.object(V.subprocess, "run", return_value=completed):
            with self.assertRaises(RuntimeError):
                V._account_status("goober-task")


if __name__ == "__main__":
    unittest.main()
