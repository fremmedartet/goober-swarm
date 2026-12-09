"""Unit tests for the operator-run provisioned sandbox validation."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import validate_sandbox_vm as V  # noqa: E402


class TestProvisionedSandboxValidation(unittest.TestCase):
    def test_builds_python_node_and_seccomp_checks(self):
        cases = dict(V.build_cases("/usr/bin/python3", "/usr/bin/node"))
        self.assertEqual(set(cases), {
            "python_process_and_thread", "python_ptrace_denied", "node_child_and_worker",
        })
        self.assertEqual(cases["python_process_and_thread"][:3],
                         ["/usr/bin/python3", "-I", "-c"])
        self.assertEqual(cases["python_ptrace_denied"][:3],
                         ["/usr/bin/python3", "-I", "-c"])
        self.assertEqual(cases["node_child_and_worker"][:2],
                         ["/usr/bin/node", "--eval"])

    def test_seccomp_probe_requires_ptrace_eprem(self):
        self.assertIn("libc.syscall", V.PYTHON_SECCOMP)
        self.assertIn("errno.EPERM", V.PYTHON_SECCOMP)
        self.assertIn("PTRACE_TRACEME", V.PYTHON_SECCOMP)

    def test_node_probe_checks_child_and_worker(self):
        self.assertIn("spawnSync", V.NODE_SMOKE)
        self.assertIn("worker_threads", V.NODE_SMOKE)
        self.assertIn("worker.once('message'", V.NODE_SMOKE)


if __name__ == "__main__":
    unittest.main()
