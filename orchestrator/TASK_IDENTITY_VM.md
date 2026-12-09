# Disposable VM task-identity validation

This is a **validation fixture, not an account-provisioning or migration script**.
It does not create users, change passwords, edit SSH configuration, alter sudoers,
change systemd units, or modify files. Do not run it against a production VM as a
substitute for a reviewed migration.

## Candidate VM prerequisites

On a disposable VM, provision a dedicated `goober-task` account manually using a
reviewed candidate configuration. Before running the validator, confirm:

- `goober-task` has a locked password, a `nologin` (or `false`) shell, no SSH
  configuration, no supplementary group memberships, and no sudo privileges.
- `aiuser` remains the trusted operator/orchestrator principal.
- `/mnt/orchestrator` and the operator home exist and are unreadable/unwritable by
  the task account. The delegated cgroup root exists and its directory and control
  files are not writable by the task account (read-only metadata visibility is allowed).
- Any additional protected paths (task DB, baseline store/key, browser profile,
  CLI state, broker sockets) exist and are supplied explicitly.
- The VM has `setpriv` and Python 3 installed.

## Run

Run as root on the disposable VM so the validator can switch to the task UID and
inspect the account metadata. Supply the actual delegated cgroup path:

```sh
sudo /usr/bin/python3 /mnt/orchestrator/orchestrator/validate_task_identity_vm.py \
  --task-user goober-task \
  --operator-user aiuser \
  --cgroup-root /sys/fs/cgroup/system.slice/ai-orchestrator.service \
  --protected-path /home/aiuser/.config \
  --protected-path /home/aiuser/.chrome-shared \
  --protected-path /home/aiuser/workspace/.goober_swarm.db
```

The script verifies the task account is distinct from root/operator, locked,
non-login, and has no supplementary groups or SSH directory. It then uses
`setpriv` to run a fixed Python probe as the task UID. The validator starts a short-lived canary process under the operator UID, then runs the task probe under the task UID. The probe checks that
configured operator-only paths cannot be opened/read or written; that the task cannot
inspect a separate canary process running as the trusted operator UID through `/proc`;
that it lacks permission to signal the operator canary; that cgroup control files
are not writable; and that noninteractive sudo is unavailable. Output contains check IDs and pass/fail only.

A missing path, inaccessible setup dependency, malformed response, or failed
check is a failure, not a skip. The validator does not test arbitrary descendant
process behavior, cgroup creation/attachment, namespace setup, network isolation,
Chrome relay behavior, SSH recovery, or service restart. It also does not prove
that no alternate path or inherited descriptor exposes protected data.

## Rollout gate

Do not change cloud-init, `aiuser` password/SSH settings, systemd service
ownership, Chrome ownership, or the `@RUN`/`@SERVE` runtime based only on this
fixture. First build a disposable candidate image, establish and test operator
recovery independently, run this validator with all real protected paths, and
add end-to-end tests for the trusted launcher creating cgroups before dropping
privileges. Review failures and the full service/permission graph before any
migration. The shared-UID production runtime remains unchanged until those gates
are met.
