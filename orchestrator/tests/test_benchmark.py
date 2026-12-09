"""Tests for bounded benchmark result collection."""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
import tempfile
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import benchmark as B  # noqa: E402


def result(case_id="repo-exploration", **overrides):
    row = {
        "case_id": case_id,
        "task_success": True,
        "correctness": True,
        "tests_passed": True,
        "tool_success": True,
        "latency_ms": 125,
        "cost_usd": 0.0,
        "input_tokens": 100,
        "output_tokens": 40,
        "quota_units": 1,
    }
    row.update(overrides)
    return row


class TestBenchmarkRunner(unittest.TestCase):
    def test_suite_has_ten_repeatable_cases(self):
        cases = B.BenchmarkRunner.cases()
        self.assertEqual(len(cases), 10)
        self.assertEqual(len({case["id"] for case in cases}), 10)
        self.assertEqual(cases[0]["id"], "repo-exploration")

    def test_records_aggregate_metrics_without_response_content(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "benchmarks.json"
            runner = B.BenchmarkRunner(path)
            run = runner.record_run("openrouter/vendor/model:free",
                                    [result(), result("bug-diagnosis", correctness=False)],
                                    max_cost_usd=0, max_runtime_seconds=1)
            self.assertEqual(run["metrics"]["task_success_rate"], 1.0)
            self.assertEqual(run["metrics"]["correctness_rate"], 0.5)
            self.assertEqual(run["metrics"]["cost_usd_total"], 0.0)
            saved = json.loads(path.read_text())
            self.assertEqual(len(saved["runs"]), 1)
            self.assertNotIn("response", path.read_text())

    def test_rejects_cost_overrun_and_runtime_overrun(self):
        with tempfile.TemporaryDirectory() as td:
            runner = B.BenchmarkRunner(Path(td) / "benchmarks.json")
            with self.assertRaises(ValueError):
                runner.record_run("provider/model", [result(cost_usd=0.01)], max_cost_usd=0)
            with self.assertRaises(ValueError):
                runner.record_run("provider/model", [result(latency_ms=1500)], max_runtime_seconds=1)
            self.assertFalse(runner.path.exists())

    def test_rejects_missing_cost_and_invalid_measurements(self):
        with tempfile.TemporaryDirectory() as td:
            runner = B.BenchmarkRunner(Path(td) / "benchmarks.json")
            row = result()
            del row["cost_usd"]
            with self.assertRaises(ValueError):
                runner.record_run("provider/model", [row])
            with self.assertRaises(ValueError):
                runner.record_run("provider/model", [result(latency_ms=float("nan"))])
            with self.assertRaises(ValueError):
                runner.record_run("provider/model", [result(task_success="yes")])

    def test_rejects_unknown_duplicate_cases_and_invalid_model_ids(self):
        with tempfile.TemporaryDirectory() as td:
            runner = B.BenchmarkRunner(Path(td) / "benchmarks.json")
            with self.assertRaises(ValueError):
                runner.record_run("provider/model", [result("unknown")])
            with self.assertRaises(ValueError):
                runner.record_run("provider/model", [result(case_id=["not", "hashable"])])
            with self.assertRaises(ValueError):
                runner.record_run("provider/model", [result(), result()])
            with self.assertRaises(ValueError):
                runner.record_run("../model", [result()])

    def test_summary_groups_runs_and_sorts_by_correctness_without_promoting_models(self):
        with tempfile.TemporaryDirectory() as td:
            runner = B.BenchmarkRunner(Path(td) / "benchmarks.json")
            runner.record_run("openrouter/vendor/a:free", [result(correctness=False)])
            runner.record_run("openrouter/vendor/a:free", [result(correctness=True)])
            runner.record_run("openrouter/vendor/b:free", [result(correctness=True, task_success=False)])
            summary = runner.summary()
            self.assertEqual(summary["run_count"], 3)
            # Correctness is the primary sort key; task success breaks ties.
            self.assertEqual(summary["models"][0]["model_id"], "openrouter/vendor/b:free")
            model_a = next(row for row in summary["models"] if row["model_id"] == "openrouter/vendor/a:free")
            self.assertEqual(model_a["run_count"], 2)
            self.assertEqual(model_a["average_metrics"]["correctness_rate"], 0.5)
            self.assertEqual(model_a["latest"]["cases"][0]["correctness"], True)
            self.assertNotIn("verified", model_a)

    def test_history_is_versioned_and_bounded(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "benchmarks.json"
            path.write_text(json.dumps({"version": 999, "runs": []}))
            with self.assertRaises(ValueError):
                B.BenchmarkRunner(path).record_run("provider/model", [result()])

    def test_history_rejects_malformed_run_rows_and_excess_history(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "benchmarks.json"
            path.write_text(json.dumps({"version": B.BENCHMARK_VERSION, "runs": [None]}))
            with self.assertRaises(ValueError):
                B.BenchmarkRunner(path).summary()
            path.write_text(json.dumps({"version": B.BENCHMARK_VERSION, "runs": [{}] * (B.MAX_HISTORY + 1)}))
            with self.assertRaises(ValueError):
                B.BenchmarkRunner(path).summary()

    def test_concurrent_threads_do_not_lose_recorded_runs(self):
        with tempfile.TemporaryDirectory() as td:
            runner = B.BenchmarkRunner(Path(td) / "benchmarks.json")
            with ThreadPoolExecutor(max_workers=8) as pool:
                futures = [
                    pool.submit(runner.record_run, f"provider/model-{i}", [result()])
                    for i in range(16)
                ]
                for future in futures:
                    future.result()
            self.assertEqual(runner.summary()["run_count"], 16)

    def test_history_rejects_symlink_targets(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "benchmarks.json"
            target = Path(td) / "target.json"
            target.write_text(json.dumps({"version": B.BENCHMARK_VERSION, "runs": []}))
            path.symlink_to(target)
            with self.assertRaises(ValueError):
                B.BenchmarkRunner(path).summary()
            self.assertEqual(json.loads(target.read_text())["runs"], [])

    def test_adjudicated_run_requires_exact_case_measurement_match(self):
        with tempfile.TemporaryDirectory() as td:
            runner = B.BenchmarkRunner(Path(td) / "benchmarks.json")
            adjudication = {
                "case_id": "repo-exploration", "task_success": True,
                "correctness": True, "tests_passed": True, "tool_success": True,
                "evidence_codes": ["reference_match"],
            }
            with self.assertRaises(ValueError):
                B.record_adjudicated_run(runner, "provider/model", [adjudication], [])
            self.assertFalse(runner.path.exists())


if __name__ == "__main__":
    unittest.main()
