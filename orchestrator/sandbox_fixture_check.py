"""Deterministic fixture-only sandbox batch check, not a model benchmark."""
import tempfile
from pathlib import Path

import benchmark

FIXTURE_PREFIX = "GOOBER_FIXTURE_CASE:"


def run_fixture_check(manifest_path, artifact_path, rootfs, *, executor_factory=None):
    """Run fixed no-input fixtures in fresh workspaces; never invokes providers/models."""
    if executor_factory is None:
        from restricted_exec import RestrictedExecutor
        executor_factory = RestrictedExecutor.from_manifest

    cases = benchmark.BENCHMARK_CASES
    results = []
    for case in cases:
        executor = executor_factory(
            rootfs, manifest_path, artifact_path,
            timeout_seconds=5, output_limit=1024,
        )
        expected = FIXTURE_PREFIX + case["id"] + "\n"
        program = 'print(' + repr(FIXTURE_PREFIX + case["id"]) + ')'
        with tempfile.TemporaryDirectory(prefix="goober-fixture-check-") as directory:
            workspace = Path(directory)
            result = executor.run(
                ["/usr/bin/python3", "-I", "-c", program],
                workspace,
            )
            passed = (
                result.get("status") == "completed"
                and result.get("returncode") == 0
                and result.get("stdout") == expected
                and result.get("stderr") == ""
            )
        cleaned = not workspace.exists()
        results.append({
            "case_id": case["id"],
            "passed": passed and cleaned,
            "workspace_cleaned": cleaned,
        })

    passed_count = sum(item["passed"] for item in results)
    return {
        "check_type": "sandbox_fixture_plumbing_only",
        "passed": passed_count == len(cases),
        "case_count": len(cases),
        "passed_count": passed_count,
        "results": results,
        "model_quality_evaluated": False,
        "provider_calls": 0,
        "benchmark_history_written": False,
    }
