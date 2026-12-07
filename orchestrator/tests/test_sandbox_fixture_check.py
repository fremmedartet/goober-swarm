"""Tests for the deterministic fixture-only sandbox batch check."""
import sys
import tempfile
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import benchmark
import sandbox_fixture_check as F  # noqa: E402


class FakeExecutor:
    def __init__(self, case_id):
        self.case_id = case_id
        self.workspace = None
        self.argv = None

    def run(self, argv, workspace):
        self.argv = argv
        self.workspace = Path(workspace)
        self.empty = list(self.workspace.iterdir()) == []
        return {
            "status": "completed", "returncode": 0,
            "stdout": F.FIXTURE_PREFIX + self.case_id + "\n", "stderr": "",
        }


class TestFixtureCheck(unittest.TestCase):
    def test_runs_all_fixed_cases_in_fresh_workspaces(self):
        executors = []
        calls = []
        def factory(*args, **kwargs):
            case_id = benchmark.BENCHMARK_CASES[len(executors)]["id"]
            executor = FakeExecutor(case_id)
            executors.append(executor)
            calls.append((args, kwargs))
            return executor

        report = F.run_fixture_check("/m", "/a", "/r", executor_factory=factory)
        self.assertTrue(report["passed"])
        self.assertEqual(report["case_count"], 10)
        self.assertEqual(report["passed_count"], 10)
        self.assertFalse(report["model_quality_evaluated"])
        self.assertEqual(report["provider_calls"], 0)
        self.assertFalse(report["benchmark_history_written"])
        self.assertEqual(len(executors), 10)
        self.assertEqual(len({str(x.workspace) for x in executors}), 10)
        for executor in executors:
            self.assertTrue(executor.empty)
            self.assertFalse(executor.workspace.exists())
            self.assertEqual(executor.argv[:2], ["/usr/bin/python3", "-I"])
        self.assertTrue(all(call[1] == {"timeout_seconds": 5, "output_limit": 1024} for call in calls))

    def test_fixture_mismatch_fails_case_without_exposing_output(self):
        class BadExecutor(FakeExecutor):
            def run(self, argv, workspace):
                self.workspace = Path(workspace)
                return {"status": "completed", "returncode": 0,
                        "stdout": "not-the-fixture\n", "stderr": "private"}
        report = F.run_fixture_check(
            "/m", "/a", "/r",
            executor_factory=lambda *a, **k: BadExecutor("repo-exploration"),
        )
        self.assertFalse(report["passed"])
        self.assertEqual(report["passed_count"], 0)
        self.assertNotIn("private", repr(report))
        self.assertNotIn("stdout", repr(report))

    def test_manifest_factory_failure_fails_closed(self):
        def fail(*args, **kwargs):
            raise RuntimeError("manifest rejected")
        with self.assertRaisesRegex(RuntimeError, "manifest rejected"):
            F.run_fixture_check("/m", "/a", "/r", executor_factory=fail)


if __name__ == "__main__":
    unittest.main()
