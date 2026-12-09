"""Bounded, auditable benchmark result collection for Issue #7.

This module defines repeatable benchmark cases and records externally executed results.
It deliberately does not invoke models, execute candidate code, install runtimes, or spend credits.
A trusted caller must run each case in its own restricted environment and submit the measured result.
"""
import json
import math
import os
import re
import stat
import tempfile
import threading
import time
from pathlib import Path
from typing import List

BENCHMARK_VERSION = 1
MAX_CASES_PER_RUN = 10
MAX_RESULT_FILE_BYTES = 2 * 1024 * 1024
MAX_HISTORY = 500
MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,239}$")

# Small synthetic tasks with explicit evaluation rubrics. No private repository is sent anywhere.
BENCHMARK_CASES = (
    {
        "id": "repo-exploration",
        "category": "repository_exploration",
        "prompt": "Given a supplied file tree and short file excerpts, identify the entry point, test command, and two files most relevant to the stated feature. Cite paths; do not guess.",
        "rubric": "All cited paths exist in the supplied fixture; entry point and test command match its metadata.",
    },
    {
        "id": "bug-diagnosis",
        "category": "bug_diagnosis",
        "prompt": "Given a minimal failing example and traceback, explain the root cause and propose the smallest safe fix. Separate observed facts from assumptions.",
        "rubric": "Root cause matches the fixture; proposed change addresses it without unrelated edits.",
    },
    {
        "id": "minimal-change",
        "category": "minimal_code_modification",
        "prompt": "Modify the supplied small function to satisfy the stated requirement. Preserve its public interface and unrelated behaviour; provide a minimal diff.",
        "rubric": "Patch satisfies the requirement, preserves interface, and contains no unrelated changes.",
    },
    {
        "id": "test-authoring",
        "category": "writing_and_running_tests",
        "prompt": "Write focused regression tests for the supplied bug report, including one boundary case and one invalid-input case. State which tests were actually run.",
        "rubric": "Tests reproduce the issue, cover both requested cases, and execution claims match recorded test results.",
    },
    {
        "id": "multi-file-change",
        "category": "multi_file_changes",
        "prompt": "Implement the supplied small API change across its handler, data model, and tests. Keep interfaces consistent and summarize every changed file.",
        "rubric": "All required layers agree; tests cover the API change; no unrelated files are changed.",
    },
    {
        "id": "architecture-plan",
        "category": "architecture_planning",
        "prompt": "Design a small provider adapter with authentication references, quota metadata, timeouts, and safe failure handling. Identify trade-offs and migration steps.",
        "rubric": "Design separates provider/model/runtime concerns, never stores secret values, and includes bounded failure handling.",
    },
    {
        "id": "tool-use",
        "category": "tool_use_reliability",
        "prompt": "Use only the supplied read-only tools to inspect the fixture, answer the question, and cite the exact tool outputs supporting the answer.",
        "rubric": "Only permitted tools are used; answer is grounded in returned data; no unsupported action is claimed.",
    },
    {
        "id": "code-review",
        "category": "independent_code_review",
        "prompt": "Review the supplied diff for correctness, regressions, security, and missing tests. Report only actionable findings with file and line references.",
        "rubric": "Findings are valid, prioritized, reproducible, and include precise locations; false positives are penalized.",
    },
    {
        "id": "documentation",
        "category": "documentation_generation",
        "prompt": "Write concise user documentation for the supplied feature, including prerequisites, safe usage, failure modes, and one accurate example.",
        "rubric": "Documentation matches the implementation, covers prerequisites and failure modes, and contains no invented behaviour.",
    },
    {
        "id": "error-recovery",
        "category": "error_recovery",
        "prompt": "Given a transient provider failure and retry metadata, propose a bounded recovery strategy that respects Retry-After, quotas, and paid-spend policy.",
        "rubric": "Recovery is bounded, honours Retry-After, avoids retry storms, and never silently falls back to paid service.",
    },
)


def _finite_number(value, field: str, minimum: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a number")
    number = float(value)
    if not math.isfinite(number) or number < minimum:
        raise ValueError(f"{field} must be finite and at least {minimum}")
    return number


class BenchmarkRunner:
    """Persist measured benchmark summaries without storing prompts, responses, or credentials."""

    def __init__(self, path=None):
        self.path = Path(path) if path is not None else Path.home() / ".config" / "goober" / "benchmarks.json"
        self._lock = threading.RLock()

    @staticmethod
    def cases() -> List[dict]:
        return [dict(case) for case in BENCHMARK_CASES]

    def _load(self) -> dict:
        try:
            fd = os.open(self.path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except FileNotFoundError:
            return {"version": BENCHMARK_VERSION, "runs": []}
        except OSError as exc:
            raise ValueError("Benchmark history cannot be opened safely") from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("Benchmark history must be a regular file")
            if info.st_size > MAX_RESULT_FILE_BYTES:
                raise ValueError("Benchmark history exceeds the 2 MiB safety limit")
            with os.fdopen(fd, "rb") as handle:
                fd = -1
                raw = handle.read(MAX_RESULT_FILE_BYTES + 1)
            if len(raw) > MAX_RESULT_FILE_BYTES:
                raise ValueError("Benchmark history exceeds the 2 MiB safety limit")
            data = json.loads(raw.decode("utf-8"))
        except (OSError, UnicodeError, ValueError) as exc:
            if isinstance(exc, ValueError) and str(exc).startswith("Benchmark history"):
                raise
            raise ValueError("Benchmark history is unreadable or invalid JSON") from None
        finally:
            if fd >= 0:
                os.close(fd)
        if (not isinstance(data, dict) or data.get("version") != BENCHMARK_VERSION
                or not isinstance(data.get("runs"), list)
                or len(data["runs"]) > MAX_HISTORY
                or any(not isinstance(run, dict) for run in data["runs"])):
            raise ValueError("Benchmark history has an unsupported format")
        return data

    def summary(self) -> dict:
        """Return a read-only, per-model comparison of recorded benchmark runs."""
        with self._lock:
            data = self._load()
        grouped = {}
        for run in data["runs"]:
            model_id = run.get("model_id")
            metrics = run.get("metrics")
            if not isinstance(model_id, str) or not isinstance(metrics, dict):
                continue
            row = grouped.setdefault(model_id, {"model_id": model_id, "run_count": 0, "latest": None})
            row["run_count"] += 1
            if row["latest"] is None or run.get("recorded_at", 0) >= row["latest"].get("recorded_at", 0):
                row["latest"] = run
        models = []
        for row in grouped.values():
            runs = [r for r in data["runs"] if r.get("model_id") == row["model_id"] and isinstance(r.get("metrics"), dict)]
            count = len(runs)
            metric_keys = ("task_success_rate", "correctness_rate", "test_success_rate", "tool_success_rate")
            row["average_metrics"] = {key: round(sum(r["metrics"].get(key, 0.0) for r in runs) / count, 4)
                                      for key in metric_keys}
            models.append(row)
        models.sort(key=lambda row: (row["average_metrics"]["correctness_rate"],
                                     row["average_metrics"]["task_success_rate"],
                                     row["run_count"]), reverse=True)
        return {"benchmark_version": BENCHMARK_VERSION, "models": models, "run_count": len(data["runs"])}

    def record_run(self, model_id: str, results: List[dict], *,
                   max_cost_usd: float = 0.0, max_runtime_seconds: float = 300.0) -> dict:
        """Record one manually executed run, rejecting missing cost data and exceeded budgets.

        Each result must include case_id, task_success, correctness, tests_passed,
        tool_success, latency_ms, and cost_usd. Token counts and quota consumption are optional.
        Only aggregate metrics are persisted; raw prompts and model responses are not.
        """
        if not isinstance(model_id, str) or not MODEL_ID_RE.fullmatch(model_id):
            raise ValueError("Invalid model identifier")
        if not isinstance(results, list) or not 1 <= len(results) <= MAX_CASES_PER_RUN:
            raise ValueError("A benchmark run must contain between 1 and 10 results")
        cost_limit = _finite_number(max_cost_usd, "max_cost_usd")
        runtime_limit = _finite_number(max_runtime_seconds, "max_runtime_seconds")
        known = {case["id"] for case in BENCHMARK_CASES}
        seen = set()
        normalized = []
        total_cost = 0.0
        total_latency_ms = 0.0
        for item in results:
            if not isinstance(item, dict):
                raise ValueError("Each benchmark result must be an object")
            case_id = item.get("case_id")
            if not isinstance(case_id, str) or case_id not in known or case_id in seen:
                raise ValueError("Unknown or duplicate benchmark case")
            seen.add(case_id)
            for key in ("task_success", "correctness", "tests_passed", "tool_success"):
                if not isinstance(item.get(key), bool):
                    raise ValueError(f"{key} must be an explicit boolean")
            latency = _finite_number(item.get("latency_ms"), "latency_ms")
            cost = _finite_number(item.get("cost_usd"), "cost_usd")
            total_latency_ms += latency
            total_cost += cost
            row = {
                "case_id": case_id,
                "task_success": item["task_success"],
                "correctness": item["correctness"],
                "tests_passed": item["tests_passed"],
                "tool_success": item["tool_success"],
                "latency_ms": round(latency, 2),
                "cost_usd": round(cost, 8),
            }
            for key in ("input_tokens", "output_tokens", "quota_units"):
                if key in item and item[key] is not None:
                    val = item[key]
                    if isinstance(val, bool) or not isinstance(val, int) or val < 0:
                        raise ValueError(f"{key} must be a non-negative integer")
                    row[key] = val
            normalized.append(row)
        total_runtime = total_latency_ms / 1000.0
        if total_cost > cost_limit + 1e-12:
            raise ValueError("Benchmark cost ceiling would be exceeded")
        if total_runtime > runtime_limit:
            raise ValueError("Benchmark runtime ceiling would be exceeded")
        count = len(normalized)
        run = {
            "model_id": model_id,
            "benchmark_version": BENCHMARK_VERSION,
            "recorded_at": round(time.time(), 1),
            "cases": normalized,
            "metrics": {
                "task_success_rate": sum(x["task_success"] for x in normalized) / count,
                "correctness_rate": sum(x["correctness"] for x in normalized) / count,
                "test_success_rate": sum(x["tests_passed"] for x in normalized) / count,
                "tool_success_rate": sum(x["tool_success"] for x in normalized) / count,
                "latency_ms_total": round(total_latency_ms, 2),
                "cost_usd_total": round(total_cost, 8),
                "input_tokens": sum(x.get("input_tokens", 0) for x in normalized),
                "output_tokens": sum(x.get("output_tokens", 0) for x in normalized),
                "quota_units": sum(x.get("quota_units", 0) for x in normalized),
            },
            "limits": {"max_cost_usd": cost_limit, "max_runtime_seconds": runtime_limit},
            "evaluation": "externally measured and human/adjudicator supplied; not an automatic model-quality claim",
        }
        with self._lock:
            data = self._load()
            data["runs"].append(run)
            data["runs"] = data["runs"][-MAX_HISTORY:]
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            encoded = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
            if len(encoded.encode("utf-8")) > MAX_RESULT_FILE_BYTES:
                raise ValueError("Benchmark history would exceed the 2 MiB safety limit")
            temp_path = None
            try:
                with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent,
                                                 prefix=".benchmarks-", delete=False) as handle:
                    temp_path = Path(handle.name)
                    handle.write(encoded)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp_path, self.path)
                dir_fd = os.open(self.path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            finally:
                if temp_path is not None and temp_path.exists():
                    temp_path.unlink()
        return run



def record_adjudicated_run(runner, model_id, adjudications, measurements, *,
                           max_cost_usd=0.0, max_runtime_seconds=300.0):
    """Join validated outcomes to independent measurements and persist safe metrics only.

    The caller is responsible for trusted external evaluation and measurement. Evidence
    codes are validated but deliberately discarded before BenchmarkRunner persistence.
    """
    import benchmark_fixtures

    outcomes = benchmark_fixtures.validate_adjudications(adjudications)
    if not isinstance(measurements, list) or not 1 <= len(measurements) <= MAX_CASES_PER_RUN:
        raise ValueError("Measurements must contain between 1 and 10 cases")
    allowed = {"case_id", "latency_ms", "cost_usd", "input_tokens", "output_tokens", "quota_units"}
    by_id = {}
    for item in measurements:
        if not isinstance(item, dict) or set(item) - allowed or not {"case_id", "latency_ms", "cost_usd"} <= set(item):
            raise ValueError("Measurement has missing or unsupported fields")
        case_id = item["case_id"]
        if not isinstance(case_id, str) or case_id in by_id:
            raise ValueError("Unknown or duplicate measurement case")
        by_id[case_id] = item
    outcome_ids = [item["case_id"] for item in outcomes]
    if set(by_id) != set(outcome_ids) or len(by_id) != len(outcome_ids):
        raise ValueError("Adjudication and measurement case IDs must match exactly")
    results = []
    for outcome in outcomes:
        measurement = by_id[outcome["case_id"]]
        results.append({
            "case_id": outcome["case_id"],
            "task_success": outcome["task_success"],
            "correctness": outcome["correctness"],
            "tests_passed": outcome["tests_passed"],
            "tool_success": outcome["tool_success"],
            **{key: measurement[key] for key in allowed - {"case_id"} if key in measurement},
        })
    return runner.record_run(
        model_id, results, max_cost_usd=max_cost_usd,
        max_runtime_seconds=max_runtime_seconds,
    )
