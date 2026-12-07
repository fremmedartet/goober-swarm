"""Deterministic local sandbox plumbing check; never invokes a model or provider."""
import tempfile
from pathlib import Path

SELF_TEST_OUTPUT = "GOOBER_SANDBOX_SELF_TEST_V1\n"
SELF_TEST_PROGRAM = 'print("GOOBER_SANDBOX_SELF_TEST_V1")'


def run_sandbox_self_test(manifest_path, artifact_path, rootfs, *, executor_factory=None):
    """Run one fixed, no-input interpreter smoke test in a fresh disposable workspace.

    This proves only that the configured interpreter can start under the current
    bubblewrap configuration. It is not a model benchmark or a hostile-code audit.
    """
    if executor_factory is None:
        from restricted_exec import RestrictedExecutor
        executor_factory = RestrictedExecutor.from_manifest

    executor = executor_factory(
        rootfs, manifest_path, artifact_path,
        timeout_seconds=5, output_limit=1024,
    )
    with tempfile.TemporaryDirectory(prefix="goober-sandbox-self-test-") as directory:
        workspace = Path(directory)
        result = executor.run(
            ["/usr/bin/python3", "-I", "-c", SELF_TEST_PROGRAM],
            workspace,
        )
        passed = (
            result.get("status") == "completed"
            and result.get("returncode") == 0
            and result.get("stdout") == SELF_TEST_OUTPUT
            and result.get("stderr") == ""
        )
        report = {
            "passed": passed,
            "status": "passed" if passed else result.get("status", "failed"),
            "returncode": result.get("returncode"),
        }
    report["workspace_cleaned"] = not workspace.exists()
    return report
