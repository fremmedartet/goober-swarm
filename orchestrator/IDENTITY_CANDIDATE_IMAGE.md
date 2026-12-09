# Disposable task-identity candidate image

**Status: build and recovery plan only. No image has been built and no VM has
been changed.** This plan deliberately does not modify the production
`packer/cloud-init/user-data`, `packer/ai-vm.pkr.hcl`, or `vm.sh`.

## Why the existing build path is not a candidate workflow

The current Packer template embeds the `aiuser` password in its SSH
provisioner configuration. Its cloud-init input also sets a literal
`aiuser` password, enables password authentication, and grants passwordless
sudo. The normal VM launcher creates/reuses `images/session-overlay.qcow2`
and mounts the host `orchestrator/` directory into the guest as writable 9p.
Do not use that template or launcher unchanged for identity migration testing.

## Candidate build requirements

Create a separate, explicitly named Packer template and cloud-init input. Keep
its output in a new directory such as `images/identity-candidate/`; never
overwrite `images/base/base-ai.qcow2` or the normal session overlay.

The candidate build must satisfy all of the following:

- Require an ephemeral operator SSH key pair generated outside the repository.
  Supply the private-key path and rendered cloud-init input as required Packer
  variables; do not provide defaults or commit generated files.
- Render cloud-init into a temporary, permission-restricted file outside the
  repository. Provision only the public key for the disposable operator account.
  Do not place a password, private key, token, or reusable credential in image
  metadata, build logs, shell history, or source control.
- Preserve a recoverable operator account for this first identity-only test.
  It must have a unique, disposable authentication method, and its access must
  be verified before running the identity validator. Do not copy the default
  `aiuser` password or password-authentication settings from the current image.
- Add `goober-task` as a locked, non-login account with no SSH keys, no sudo
  rule, and no supplementary groups. Confirm its UID differs from the operator
  UID. Do not grant it access to operator home, service state, or host mounts.
- Build the image without launching the production `vm.sh` workflow. Do not
  attach the production persistent overlay, mount the live source tree with 9p,
  forward UI/MCP/SSH ports, or reuse production browser/CLI state.
- Keep the candidate's disk, cloud-init seed, temporary credentials, and logs
  in a dedicated disposable directory with restrictive permissions. Destroy
  temporary credentials after the recovery test and retain only non-secret
  build evidence.

## Operator recovery gate

Before testing task isolation:

1. Record the candidate image checksum and create a fresh, candidate-only
   writable overlay. Keep the base image immutable.
2. Boot with a local console available to the operator. Do not rely solely on
   network SSH for recovery.
3. Verify the unique operator SSH key works, host-key checking is enabled with
   a newly enrolled candidate host key, and console login/recovery works.
4. Verify the operator can stop the VM, discard the candidate overlay, and
   boot a fresh overlay from the immutable candidate base.
5. Exercise a deliberately broken SSH configuration on a disposable overlay
   and recover through the console. Do not proceed if this recovery path is
   untested or if the operator can lock themselves out.
6. Confirm the candidate cannot reach production services or production data.

The identity validator is then run as root against the candidate with the
actual operator-only paths and delegated cgroup path. A passing result is
necessary but not sufficient: separately test cgroup creation/attachment,
namespace setup, descendant cleanup, browser isolation, service restart, and
operator recovery. Keep the production shared-UID runtime unchanged until all
review gates pass.

## Current execution status

- Repository inspection only: current Packer and cloud-init inputs are not
  suitable for a disposable identity candidate.
- No candidate-specific Packer template or cloud-init input has been built.
- No image has been built or booted; no credentials have been generated.
- No VM, production configuration, or persistent overlay has been modified.
- No authorized VM command interface is available in this workflow.

This document is a checklist, not evidence that any gate has passed.
