#!/usr/bin/env python3
"""Operator-run identity isolation checks for a disposable, provisioned VM.

Run as root only on a disposable candidate VM after provisioning a dedicated
non-login task account. This validates account metadata and launches fixed,
read-only probes as the task and operator UIDs; it never runs repository code.
"""
import argparse
import json
import os
from pathlib import Path
import pwd
import shutil
import select
import subprocess
import sys

TASK_PROBE = r"""
import json, os, subprocess, sys
config = json.loads(sys.argv[1])
checks = []

def denied_open(path, flags):
    try:
        fd = os.open(path, flags | getattr(os, "O_CLOEXEC", 0))
    except OSError as exc:
        return exc.errno in (1, 13)  # EPERM, EACCES
    else:
        os.close(fd)
        return False

def denied_create_in_directory(path, index):
    # Actually attempt an exclusive create: access(2) alone is only advisory
    # and can disagree with the task's effective filesystem permissions.
    probe = os.path.join(path, ".goober-identity-probe-" + str(os.getpid()) + "-" + str(index))
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(probe, flags, 0o600)
    except OSError as exc:
        return exc.errno in (1, 13, 30)  # EPERM, EACCES, EROFS
    else:
        os.close(fd)
        try:
            os.unlink(probe)
        except OSError:
            pass
        return False

for index, item in enumerate(config["protected"]):
    path, is_dir, deny_read = item
    if deny_read:
        read_denied = (
            denied_open(path, os.O_RDONLY | (getattr(os, "O_DIRECTORY", 0) if is_dir else 0))
            and not os.access(path, os.R_OK, effective_ids=True)
        )
    else:
        read_denied = True
    if is_dir:
        write_denied = denied_create_in_directory(path, index)
    else:
        write_denied = (
            not os.access(path, os.W_OK, effective_ids=True)
            and denied_open(path, os.O_WRONLY)
        )
    checks.append(("protected_" + str(index), read_denied and write_denied))

pid = config["operator_pid"]
for suffix in ("environ", "fd", "mem"):
    path = "/proc/" + str(pid) + "/" + suffix
    flags = os.O_RDONLY | (getattr(os, "O_DIRECTORY", 0) if suffix == "fd" else 0)
    checks.append(("operator_proc_" + suffix, denied_open(path, flags)))

try:
    os.kill(pid, 0)
except PermissionError:
    checks.append(("operator_signal_permission", True))
except ProcessLookupError:
    checks.append(("operator_signal_permission", False))
else:
    checks.append(("operator_signal_permission", False))

checks.append(("no_supplementary_groups", os.getgroups() == []))
checks.append(("expected_uid", os.geteuid() == config["task_uid"]))
checks.append(("expected_gid", os.getegid() == config["task_gid"]))

sudo = config.get("sudo")
if sudo:
    try:
        result = subprocess.run(
            [sudo, "-n", "-l"], stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=3, check=False,
        )
        checks.append(("sudo_unavailable", result.returncode != 0))
    except (OSError, subprocess.TimeoutExpired):
        checks.append(("sudo_unavailable", False))
else:
    checks.append(("sudo_unavailable", True))

print(json.dumps({"checks": [{"id": name, "passed": bool(ok)} for name, ok in checks]},
                 sort_keys=True))
"""

OPERATOR_CANARY = "import os,time; os.write(1,b\'ready\\n\'); time.sleep(30)"


def _account_status(username):
    result = subprocess.run(
        ["/usr/bin/passwd", "-S", username], stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        timeout=5, check=False,
    )
    if result.returncode != 0:
        raise RuntimeError("unable to inspect task account password status")
    fields = result.stdout.split()
    if len(fields) < 2 or fields[0] != username:
        raise RuntimeError("unexpected task account status response")
    return fields[1]


def _protected_paths(operator_home, cgroup_root, extra_paths, orchestrator_path="/mnt/orchestrator"):
    values = [(operator_home, True), (orchestrator_path, True)]
    values.extend((raw, True) for raw in extra_paths)
    values.append((cgroup_root, False))
    result = []
    seen = set()
    for raw, deny_read in values:
        path = Path(raw)
        if not path.is_absolute() or not path.exists():
            raise RuntimeError("protected path must exist and be absolute")
        # Reject symlinks in every component, not only at the leaf.
        current = Path("/")
        for component in path.parts[1:]:
            current = current / component
            if current.is_symlink():
                raise RuntimeError("protected path contains a symlink component")
        resolved = str(path)
        if resolved in seen:
            continue
        seen.add(resolved)
        if not (path.is_dir() or path.is_file()):
            raise RuntimeError("protected path must be a regular file or directory")
        result.append((resolved, path.is_dir(), deny_read))

    cgroup = Path(cgroup_root)
    if not cgroup.is_dir():
        raise RuntimeError("delegated cgroup root must be a directory")
    required_controls = ("cgroup.procs", "cgroup.subtree_control")
    optional_controls = (
        "cgroup.freeze", "cgroup.kill", "cgroup.threads",
        "cpu.max", "memory.max", "memory.swap.max", "pids.max",
    )
    for name in required_controls + optional_controls:
        control = cgroup / name
        if name in required_controls and not control.is_file():
            raise RuntimeError("delegated cgroup control file is missing")
        if control.is_symlink():
            raise RuntimeError("delegated cgroup control file is unsafe")
        if control.exists():
            if not control.is_file():
                raise RuntimeError("delegated cgroup control file is unsafe")
            result.append((str(control), False, False))
    return result


def _start_operator_canary(setpriv, python, operator, env):
    command = [
        setpriv, "--reuid", str(operator.pw_uid),
        "--regid", str(operator.pw_gid), "--init-groups",
        "--", python, "-I", "-c", OPERATOR_CANARY,
    ]
    process = subprocess.Popen(
        command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, env=env, close_fds=True,
        start_new_session=True,
    )
    try:
        # Wait until Python has exec'd under the operator UID, not merely until
        # the intermediate setpriv process has been forked.
        ready, _, _ = select.select([process.stdout], [], [], 5)
        if not ready or process.stdout.readline() != b"ready\n":
            raise RuntimeError("operator-identity canary did not become ready")
        return process
    except Exception:
        process.kill()
        process.wait(timeout=3)
        if process.stdout:
            process.stdout.close()
        raise


def validate(task_user, operator_user, cgroup_root, extra_paths=(),
             orchestrator_path="/mnt/orchestrator"):
    if os.geteuid() != 0:
        raise RuntimeError("run this validator as root on the disposable VM")
    task = pwd.getpwnam(task_user)
    operator = pwd.getpwnam(operator_user)
    if task.pw_uid in (0, operator.pw_uid) or operator.pw_uid == 0:
        raise RuntimeError("task, operator, and root identities must be distinct")
    if Path(task.pw_shell).name not in ("nologin", "false"):
        raise RuntimeError("task account must use a non-login shell")
    if _account_status(task_user) != "L":
        raise RuntimeError("task account password must be locked")
    if set(os.getgrouplist(task_user, task.pw_gid)) - {task.pw_gid}:
        raise RuntimeError("task account must have no supplementary group memberships")
    task_home = Path(task.pw_dir)
    if task_home.exists() and ((task_home / ".ssh").exists() or (task_home / ".ssh").is_symlink()):
        raise RuntimeError("task account must not have an SSH configuration directory")

    protected = _protected_paths(operator.pw_dir, cgroup_root, extra_paths,
                                  orchestrator_path=orchestrator_path)
    setpriv = shutil.which("setpriv")
    if not setpriv:
        raise RuntimeError("setpriv is required to run the fixed probe as the task UID")
    python = os.path.abspath(sys.executable)
    env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C"}
    canary = _start_operator_canary(setpriv, python, operator, env)
    try:
        config = {
            "protected": protected,
            "operator_pid": canary.pid,
            "task_uid": task.pw_uid,
            "task_gid": task.pw_gid,
            "sudo": shutil.which("sudo"),
        }
        result = subprocess.run(
            [setpriv, "--reuid", str(task.pw_uid), "--regid", str(task.pw_gid),
             "--clear-groups", "--", python, "-I", "-c", TASK_PROBE, json.dumps(config)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, timeout=15, check=False, env=env,
        )
        if result.returncode != 0:
            raise RuntimeError("task identity probe failed to start or complete")
        try:
            report = json.loads(result.stdout)
        except (TypeError, ValueError) as exc:
            raise RuntimeError("task identity probe returned an invalid report") from exc
        checks = report.get("checks")
        if not isinstance(checks, list) or not checks:
            raise RuntimeError("task identity probe returned no checks")
        return {"passed": all(item.get("passed") is True for item in checks),
                "checks": checks}
    finally:
        canary.terminate()
        try:
            canary.wait(timeout=3)
        except subprocess.TimeoutExpired:
            canary.kill()
            canary.wait(timeout=3)
        finally:
            if canary.stdout:
                canary.stdout.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task-user", default="goober-task")
    parser.add_argument("--operator-user", default="aiuser")
    parser.add_argument("--cgroup-root", required=True,
                        help="trusted delegated cgroup directory; task UID must not be able to write it")
    parser.add_argument("--orchestrator-path", default="/mnt/orchestrator",
                        help="host-backed orchestrator source mount to protect")
    parser.add_argument("--protected-path", action="append", default=[],
                        help="additional existing operator-only file/directory to probe (repeatable)")
    args = parser.parse_args(argv)
    try:
        report = validate(args.task_user, args.operator_user, args.cgroup_root,
                          args.protected_path, args.orchestrator_path)
    except Exception as exc:
        print(json.dumps({"passed": False, "setup_error": type(exc).__name__}))
        return 2
    print(json.dumps(report, sort_keys=True))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
