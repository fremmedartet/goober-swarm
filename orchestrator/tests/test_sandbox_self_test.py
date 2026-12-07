"""Tests for the deterministic sandbox smoke test."""
import sys
import tempfile
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sandbox_self_test as S  # noqa: E402


class FakeExecutor:
    def __init__(self, result):
        self.result = result
        self.argv = None
        self.workspace = None

    def run(self, argv, workspace):
        self.argv = argv
        self.workspace = Path(workspace)
        self.assert_empty = list(self.workspace.iterdir()) == []
        return self.result


class TestSandboxSelfTest(unittest.TestCase):
    def test_runs_only_fixed_interpreter_fixture_and_cleans_workspace(self):
        fake = FakeExecutor({
            "status": "completed", "returncode": 0,
            "stdout": S.SELF_TEST_OUTPUT, "stderr": "",
        })
        factory_calls = []
        def factory(*args, **kwargs):
            factory_calls.append((args, kwargs))
            return fake

        result = S.run_sandbox_self_test(
            "/manifest", "/artifact", "/rootfs", executor_factory=factory,
        )
        self.assertEqual(len(factory_calls), 1)
        self.assertEqual(factory_calls[0][0], ("/rootfs", "/manifest", "/artifact"))
        self.assertEqual(factory_calls[0][1], {"timeout_seconds": 5, "output_limit": 1024})
        self.assertEqual(fake.argv, ["/usr/bin/python3", "-I", "-c", S.SELF_TEST_PROGRAM])
        self.assertTrue(fake.assert_empty)
        self.assertTrue(result["passed"])
        self.assertTrue(result["workspace_cleaned"])
        self.assertFalse(fake.workspace.exists())

    def test_nonzero_or_unexpected_output_fails(self):
        for result_data in (
            {"status": "completed", "returncode": 1, "stdout": S.SELF_TEST_OUTPUT, "stderr": ""},
            {"status": "completed", "returncode": 0, "stdout": "unexpected", "stderr": ""},
            {"status": "timeout", "returncode": None, "stdout": "", "stderr": ""},
            {"status": "completed", "returncode": 0, "stdout": S.SELF_TEST_OUTPUT, "stderr": "warning"},
        ):
            with self.subTest(result=result_data):
                fake = FakeExecutor(result_data)
                result = S.run_sandbox_self_test(
                    "/manifest", "/artifact", "/rootfs",
                    executor_factory=lambda *a, **k: fake,
                )
                self.assertFalse(result["passed"])
                self.assertTrue(result["workspace_cleaned"])

    def test_factory_failure_propagates_fail_closed(self):
        def fail(*args, **kwargs):
            raise RuntimeError("manifest rejected")
        with self.assertRaisesRegex(RuntimeError, "manifest rejected"):
            S.run_sandbox_self_test("/m", "/a", "/r", executor_factory=fail)


if __name__ == "__main__":
    unittest.main()
