"""Operator-run end-to-end checks for the provisioned RestrictedExecutor.

Run as the orchestrator service identity with the production cgroup delegation
and a trusted, manifest-validated sandbox image configured.
"""
import argparse
import json
import os
import platform
import tempfile
from pathlib import Path

from restricted_exec import RestrictedExecutor

PTRACE_SYSCALLS = {"x86_64": 101, "amd64": 101, "aarch64": 117, "arm64": 117}

PYTHON_SMOKE = r"""
import subprocess, sys, threading
subprocess.run([sys.executable, "-I", "-c", "pass"], check=True)
thread = threading.Thread(target=lambda: None)
thread.start()
thread.join()
"""

PYTHON_SECCOMP = r"""
# ptrace(PTRACE_TRACEME, 0, 0, 0): request value 0 is PTRACE_TRACEME.
import ctypes, errno, platform
numbers = {"x86_64": 101, "amd64": 101, "aarch64": 117, "arm64": 117}
number = numbers.get(platform.machine().lower())
if number is None:
    raise SystemExit("unsupported syscall ABI")
libc = ctypes.CDLL(None, use_errno=True)
ctypes.set_errno(0)
result = libc.syscall(number, 0, 0, 0, 0, 0, 0)
error = ctypes.get_errno()
if result != -1 or error != errno.EPERM:
    raise SystemExit("ptrace was not denied with EPERM")
"""

NODE_SMOKE = r"""
const { spawnSync } = require('node:child_process');
const { Worker } = require('node:worker_threads');
const child = spawnSync(process.execPath, ['-e', 'process.exit(0)'], { encoding: 'utf8' });
if (child.error || child.status !== 0) process.exit(21);
new Promise((resolve, reject) => {
  const worker = new Worker('postMessage(42)', { eval: true });
  worker.once('message', value => value === 42 ? resolve() : reject(new Error('bad worker result')));
  worker.once('error', reject);
}).then(() => process.exit(0), () => process.exit(22));
"""


def build_cases(python_path, node_path):
    return [
        ("python_process_and_thread", [python_path, "-I", "-c", PYTHON_SMOKE]),
        ("python_ptrace_denied", [python_path, "-I", "-c", PYTHON_SECCOMP]),
        ("node_child_and_worker", [node_path, "--eval", NODE_SMOKE]),
    ]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", default=os.environ.get("GOOBER_SANDBOX_MANIFEST"))
    parser.add_argument("--artifact", default=os.environ.get("GOOBER_SANDBOX_ARTIFACT"))
    parser.add_argument("--rootfs", default=os.environ.get("GOOBER_SANDBOX_ROOTFS"))
    parser.add_argument("--python", default="/usr/bin/python3")
    parser.add_argument("--node", default="/usr/bin/node")
    args = parser.parse_args(argv)

    if not all((args.manifest, args.artifact, args.rootfs)):
        parser.error("set GOOBER_SANDBOX_MANIFEST, GOOBER_SANDBOX_ARTIFACT, and GOOBER_SANDBOX_ROOTFS")
    if platform.machine().lower() not in PTRACE_SYSCALLS:
        parser.error("ptrace syscall probe is not defined for this host ABI")

    try:
        manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
        allowed = manifest.get("runtime_executables", [])
        required = (args.python, args.node)
        missing = [path for path in required if path not in allowed]
        if missing:
            raise RuntimeError("manifest runtime_executables must explicitly allow Python and Node")
        runner = RestrictedExecutor.from_manifest(
            args.rootfs, args.manifest, args.artifact, timeout_seconds=15, output_limit=1024,
        )
    except Exception as exc:
        print(json.dumps({"passed": False, "setup_error": type(exc).__name__}))
        return 2

    results = []
    for case_id, command in build_cases(args.python, args.node):
        try:
            with tempfile.TemporaryDirectory(prefix="goober-sandbox-validation-") as workspace:
                result = runner.run(command, workspace)
            passed = (result.get("status") == "completed" and result.get("returncode") == 0)
        except Exception:
            passed = False
        results.append({"case": case_id, "passed": passed})

    report = {"passed": all(item["passed"] for item in results), "checks": results}
    print(json.dumps(report, sort_keys=True))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
