# Repository command sandbox design

**Status: design proposal only.** The current `RestrictedExecutor` is a benchmark/fixture runner, not yet a safe replacement for the general `@RUN` or `@SERVE` paths. Those paths still start shell commands directly as `aiuser`. Do not infer that configuring a sandbox image enables command isolation.

## Security objective

Treat repository code, build scripts, package lifecycle hooks, test fixtures, and server processes as hostile. A command may read and write only an isolated task snapshot, use explicitly supplied non-secret inputs, consume bounded resources, and produce bounded output. It must not inherit orchestrator credentials or access the host, other tasks, browser state, service sockets, or the public network by default.

Approval remains a separate authorization decision. It does not replace containment.

## Required execution contract

The orchestrator should submit a structured request to a local execution service; the model must never select host paths, Bubblewrap options, environment variables, mount points, cgroup paths, or executable policy.

Request fields:
- task ID and subtask ID, resolved by the orchestrator (not accepted as filesystem paths);
- operation kind: one-shot command or development server;
- command text, treated as untrusted shell input;
- requested listen port for a server, allocated and validated by the orchestrator;
- bounded timeout and output policy selected from server-side policy, not model input.

The service resolves the active repository for that task, snapshots it, constructs a manifest-validated executor, and returns a bounded result. Unknown task state, missing image configuration, failed validation, unavailable cgroup delegation, Bubblewrap/seccomp failure, or cleanup failure must fail closed.

## Repository snapshot and change handling

Do **not** bind the live workspace or the user's home directory into the sandbox. The live tree contains `.git` metadata, remotes, possible credential helpers, hidden orchestrator state, and may contain symlinks. The existing `WorkspaceManager._safe_path` protects orchestrator file operations; it is not a security boundary for a process given a host directory mount.

For each execution:
1. Create a fresh private snapshot from the task's active repository using a no-follow traversal. Reject or safely materialize symlinks; never copy a symlink that can resolve outside the snapshot. Exclude `.git`, `.goober`, `.env*`, swarm databases, credential files, sockets, device nodes, and other explicitly denied paths. Define the denylist centrally and test it.
2. Mount only that snapshot at `/workspace`, writable for the command, with the sandbox rootfs read-only. Do not mount the host workspace, home, orchestrator source tree, Docker/Podman sockets, SSH agent, browser profile, or service credentials.
3. Keep the snapshot private to the task. Serialize conflicting executions for the same task or use immutable input revisions; never allow one task to observe another task's in-progress files.
4. After the process exits, harvest changes through a trusted host-side copier. Validate every path component without following symlinks, enforce file-count/size limits, reject special files and unsafe symlinks, and detect conflicts against the source revision. Apply only validated changes atomically. If validation or cleanup fails, do not partially publish the snapshot; retain it for operator diagnosis under a bounded retention policy.
5. Keep Git operations that need credentials in the trusted orchestrator integration, not in the command sandbox. If commands need repository metadata, provide a minimal sanitized read-only view with no remotes, hooks, credential helpers, or config includes; otherwise omit `.git` and document the limitation.

The first implementation should prefer correctness and isolation over speed. Snapshot copying can be optimized only after adversarial path and race tests exist.

## Process and network isolation

- Use the existing manifest-gated `RestrictedExecutor.from_manifest` path only after the image is independently built, pinned, and validated. It currently requires an empty temporary workspace and therefore needs a carefully reviewed extension for a supplied snapshot; do not weaken that empty-workspace guard in place.
- Preserve user, PID, IPC, UTS, network, and cgroup namespace isolation, capability dropping, seccomp, per-sandbox cgroup-v2 limits, rlimits, bounded output, timeout, and deterministic cleanup. Missing enforcement is an error, not a fallback.
- Default to no network namespace connectivity. If a future use case needs package downloads or a dev-server port, add a separate narrow broker/proxy capability with destination and port policy; do not share the host network namespace.
- Give commands a minimal fixed environment (`PATH`, `HOME` inside sandbox, locale, and only the allocated `PORT` for servers). Never forward the orchestrator environment or secret-bearing variables.
- Enforce one global concurrency limit and per-task limits. A server consumes a slot and its cgroup for its entire lifetime; stop it on task completion, cancellation, timeout, restart, and orchestrator shutdown. Cleanup must kill the cgroup, wait for it to empty, and remove it.
- Store server logs outside the sandbox in bounded files, redact before any model-visible return, and never trust log contents as instructions.

## `@RUN` and `@SERVE` integration

Replace both direct `asyncio.create_subprocess_shell` call sites with one shared execution-service API:
- `run(request)` returns bounded status, exit code, and sanitized output.
- `start_server(request)` returns a server handle only after the sandbox process is confirmed alive and the allocated port is reachable through the explicitly permitted local path.
- `stop_server(handle)` terminates the sandbox cgroup, not only the direct process group.
- `stop_task(task_id)` and shutdown cleanup terminate all associated server cgroups.

Keep `run_mode` authorization checks before dispatch. The `off` mode rejects; `ask` creates an approval request; `all` skips the prompt but never skips sandboxing. The existing "safe read-only" shortcut must also execute inside the sandbox. It is not safe to leave any command path running directly on the host.

Do not expose a generic host-shell API to models. The shell is acceptable only inside the constrained snapshot and namespace. Host-side operations remain typed, fixed operations owned by trusted code.

## Port and browser interaction

The current browser runs outside the command sandbox and can reach guest loopback services. A server must not gain access to the host network just because the browser needs to view it. Use a narrowly scoped relay from the trusted orchestrator/browser boundary to one allocated server port; never share the network namespace or expose arbitrary host ports. Validate task ownership and server handle on every relay request. Until that relay exists, keep `@SERVE` disabled when the isolated network model cannot support it.

## Acceptance tests before rollout

- Snapshot excludes `.git`, hidden state, environment files, sockets, symlink escapes, and special files.
- Symlink races, hard links, path traversal, Unicode paths, and replacement/rename attacks cannot escape the snapshot or overwrite host paths during harvest.
- A command cannot read host home, service credentials, SSH agent, browser profile, orchestrator source, another task, or host processes.
- Network is unavailable by default; DNS, loopback, IPv4, IPv6, and raw-socket probes cannot reach host or external services.
- Shell metacharacters and command substitution remain inside the sandbox; executable allowlists and seccomp remain enforced.
- Timeout, cancellation, task finish, server crash, orchestrator restart, output overflow, cgroup saturation, and cleanup errors all leave no surviving process or cgroup.
- Concurrent tasks cannot see or overwrite each other's snapshots; conflicting harvests fail without partial writes.
- User approval and Always-allow preferences never bypass isolation.
- Model-visible output and server logs are bounded and pass through the existing secret-redaction path.
- A disposable VM integration test proves the actual provisioned kernel, Bubblewrap, seccomp, cgroup delegation, and browser relay behavior. Unit tests alone are insufficient.

## Delivery sequence

1. Build the snapshot copier and adversarial tests as a standalone module; do not connect it to execution yet.
2. Extend the executor through a new explicit API for a pre-created private snapshot, preserving the existing empty-workspace fixture API and tests.
3. Add a one-shot `@RUN` integration behind a disabled-by-default feature flag; prove fail-closed behavior on a disposable VM.
4. Add lifecycle-managed `@SERVE` and a port relay only after cgroup ownership, cancellation, restart, and browser access tests pass.
5. Enable by default only after an independent security review and live disposable-VM validation.

No part of this proposal is implemented by this document.
