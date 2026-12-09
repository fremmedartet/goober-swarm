# SSH deployment broker design

Status: **design only**. No SSH client, key, host inventory, remote command endpoint, or deployment service is implemented by this document.

## Purpose and trust boundary

SSH may eventually support controlled deployment and host maintenance for provisioned Goober Swarm VMs. It is a privileged control-plane capability, not a general-purpose Goober tool.

The model may request a named operation with structured, untrusted arguments. A policy-enforcing broker—not the model, task process, browser, or extension—authenticates the caller, validates the request, obtains approval where required, selects a preconfigured target, and performs the fixed operation. The broker owns SSH credentials and the network connection. No private key, agent socket, SSH config, known-hosts file, or unrestricted SSH executable is mounted into task sandboxes.

## Current repository deployment baseline (inspected 2026-12-09)

The existing VM lifecycle is not yet a remote artifact deployment system:

- `packer/ai-vm.pkr.hcl` builds `images/base/base-ai.qcow2` from the Ubuntu 24.04 cloud image and runs `scripts/provision.sh`. Packer currently authenticates its build SSH session with a configured username/password.
- `packer/cloud-init/user-data` currently creates `aiuser` with a literal default password, leaves password login enabled, and enables keyboard-interactive authentication. This is a credential/bootstrap blocker: do not reuse that account or password as a broker identity, and do not expose this VM to a broker until password authentication is removed or replaced with a reviewed, unique, operator-controlled enrollment mechanism. Any migration must preserve a deliberate recovery path and be tested on a disposable image first.
- `vm.sh up` starts QEMU with a persistent `images/session-overlay.qcow2` over the base image and forwards guest SSH port 22 to host loopback port 2222. The documented `ssh -p 2222 aiuser@127.0.0.1` path is an operator convenience, not a broker API or proof of host identity enrollment.
- QEMU mounts the host's `orchestrator/` directory into the guest at `/mnt/orchestrator` using writable 9p. `ai-orchestrator.service` runs from that mount and enables Uvicorn reload. Consequently, source updates currently arrive through the host filesystem mount; there is no immutable application release artifact, remote staging directory, activation pointer, or application rollback transaction in this path.
- The Packer QCOW2 image is a base-image build output; the persistent overlay contains VM state and must not be treated as a disposable application release artifact.

These facts make a live-VM SSH prototype premature. First resolve SSH bootstrap/authentication and host-key enrollment, then define what is actually deployed (base image, application source, or a separately packaged release) and how rollback interacts with the persistent overlay and writable 9p source mount. Do not add a broker account to the current password-authenticated image as a shortcut.

## Recommended first prototype

Use a disposable synthetic SSH target in CI or a local test harness, with generated throwaway host keys and a test-only identity. Exercise only a read-only fixed operation such as `health.v1`; test host-key pinning, inventory selection, forced-command protocol validation, bounded output, timeout, and audit events. The test target must contain no real credentials, production data, or connection to a real VM. Keep this prototype isolated from the orchestrator API and Goober tools until its trust boundary is reviewed.

A live VM pilot is gated on: removal of shared/default SSH credentials; unique host identity enrollment and pinned host keys; a documented dedicated account and server-side forced-command; a decision on the deployment artifact and rollback model; and verified network isolation. None of those gates is currently claimed complete.

## Components and trust separation

1. **Request adapter (orchestrator):** accepts only a versioned operation identifier and schema-validated arguments. It cannot accept a host string, SSH option, arbitrary command, shell fragment, environment override, or filesystem path from a model.
2. **Policy/approval service:** resolves the caller's identity and capability, classifies impact, checks target and environment policy, and binds approval to the exact operation, target, artifact digest, and expiry. A changed argument creates a new request and requires new approval.
3. **SSH broker (separate service identity):** the only component with access to the SSH credential store and outbound SSH network path. It loads a fixed inventory and pinned host keys; it never exposes an interactive shell or forwards an agent.
4. **Target host:** uses a dedicated non-personal account and forced-command or similarly constrained server-side entry point. The account cannot become unrestricted root. Privileged steps are narrowly delegated to root-owned, argument-validating helpers.
5. **Audit sink:** append-only operation events record authenticated initiator, broker identity, operation/version, target inventory ID, artifact digest where relevant, approval reference, start/end time, result code, and redacted bounded output. Audit failure blocks high-impact actions.

Keep the broker on a separate service account and preferably a separate host/service boundary from the general orchestrator. Do not share the orchestrator's Unix identity with the SSH credential owner. Do not give task sandboxes, marketplace extensions, browser sessions, or Goober CLI processes access to the broker's socket or credentials.

## Request contract

Use a closed, versioned schema. Illustrative requests:

- `host.health.v1`: inventory target ID only; read-only status.
- `service.status.v1`: target ID plus an enum service ID from inventory.
- `artifact.stage.v1`: target ID, immutable artifact digest, and release ID.
- `deployment.activate.v1`: staged release ID and target ID; approval required.
- `deployment.rollback.v1`: target ID and a previously recorded known-good release ID; approval required.

The actual schemas must use strict types, reject unknown fields, cap string lengths, reject duplicate/ambiguous identifiers, and validate every value against inventory. There is deliberately no `ssh.exec`, `shell`, `command`, arbitrary path, or free-form remote argument operation. Any future operation is a separately reviewed code change with a documented side-effect class, timeout, output cap, idempotency behavior, and tests.

## Connection and credential rules

- Pin host keys or host certificates from a trusted provisioning channel. Enforce strict checking; unknown or changed host identity is a hard failure, never an interactive prompt or auto-accept.
- Select hosts only by immutable inventory ID. Inventory owns hostname/address, environment, port, account, host-key identity, allowed operations, and maintenance window.
- Use a dedicated deploy identity, short-lived SSH certificates where practical, scoped principals, and rotation/revocation. Private keys remain in a secret broker or protected agent owned by the SSH service. Never return credentials or key material to the caller.
- Disable agent forwarding, X11 forwarding, TCP forwarding, PTY allocation, user-controlled proxy commands, and user-controlled SSH configuration. Do not accept model-provided SSH flags.
- Restrict outbound network access to the approved host inventory and SSH port. A network firewall/egress policy is a second boundary; application hostname checks alone are not sufficient.
- On the host, use a forced command or dedicated subsystem with a closed request protocol. Validate again server-side. Do not rely on client-side validation as the only guard.

## Deployment transaction

1. Build and review the release artifact in CI; produce a cryptographic digest and signed provenance.
2. Broker verifies signature, provenance, digest, target compatibility, and release policy before transfer.
3. Stage into a new immutable release directory using a fixed server-side helper. Do not overwrite the active release.
4. Verify staged contents and run bounded pre-activation checks.
5. For production, present a human-readable preview containing target/environment, release digest, intended service impact, and rollback target. Require a fresh, authenticated approval bound to those exact fields.
6. Activate through an atomic pointer/symlink or equivalent host-side transaction, then run bounded health checks.
7. If activation or health checks fail, automatically restore the recorded previous known-good release only when the rollback action is deterministic and safe; otherwise stop and require operator intervention. Record the resulting state.
8. Never blindly retry an ambiguous activation, payment-like operation, or other non-idempotent step. Reconcile remote state first.

Staging and production are separate environments and credentials. A staging success is not proof of production readiness.

## Approvals and operational safeguards

Read-only health/status may be permitted to a narrow service capability with rate limits. Staging requires a release policy check. Production activation, rollback, service restart, host reboot, firewall/network changes, credential changes, and destructive maintenance require explicit operator approval. Approval must expire, be single-use, resist replay, and be invalidated by any change to target, artifact, operation, or arguments.

Provide cancellation, bounded concurrency per host/environment, lock/lease protection against overlapping deployments, connect/command/overall timeouts, strict output byte limits, and redaction before persistence or display. Do not treat cancellation as proof that a remote operation stopped; reconcile state after connection loss. Break-glass access is a separate human-owned process with strong authentication, short expiry, alerting, and independent audit—not a model-callable fallback.

Treat repository content, release metadata, remote banners, logs, and command output as untrusted data. They may inform diagnosis but cannot alter broker policy, host inventory, approval requirements, or subsequent commands.

## Failure behavior

Fail closed on unknown operation/version, unknown target, malformed arguments, missing approval, expired/replayed approval, audit unavailability for protected actions, unavailable/revoked credential, host-key mismatch, unexpected remote protocol response, output overflow, timeout, or uncertain deployment state. Do not downgrade to password auth, accept a new host key, disable checking, or fall back to arbitrary shell. Return a bounded error code and correlation ID; keep sensitive diagnostics in the protected audit channel.

## Test and acceptance criteria

Before any VM access is enabled, test at minimum:

- unknown operation, schema extension, malformed IDs, oversized values, path/shell metacharacters, and option-injection payloads are rejected;
- model/task/extension identities cannot connect to broker sockets, read credentials, or access the SSH agent;
- unknown host and host-key mismatch fail closed; rotation to an explicitly trusted key works;
- inventory target/environment restrictions and outbound egress restrictions both hold;
- forced-command rejects unrecognized operation IDs and malformed or replayed requests;
- approval is bound to the exact target, release digest, operation, and expiry; edits and replay fail;
- concurrent deployments serialize; cancellation, timeout, disconnect, partial stage, failed health check, and rollback leave a reconciled, auditable state;
- logs and errors redact credentials and sensitive arguments and enforce output limits;
- credential rotation and revocation take effect without exposing key material;
- staging end-to-end tests pass before production is considered.

A security review must verify the broker's service identity, filesystem permissions, socket ACLs, network policy, host-side forced command, root helper, and audit durability. A unit test or successful SSH connection alone is not evidence that the trust boundary is enforced.

## Delivery sequence

1. Inventory existing VM provisioning and deployment lifecycle; document target identities, host-key enrollment, release format, and rollback mechanism.
2. Implement and test a read-only broker prototype with a synthetic SSH target and no production credentials.
3. Add signed artifact staging to a disposable staging VM; validate host-side restrictions and rollback.
4. Add exact-action approval and durable audit before enabling production activation.
5. Conduct adversarial testing and independent review; enable only explicitly allowlisted hosts and operations.

Until these gates are met, deployment remains the existing human-operated provisioning process. This document does not authorize or implement remote access.
