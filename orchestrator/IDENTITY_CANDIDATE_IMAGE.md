# Disposable task-identity candidate image

**Status: built, booted and validated on 2026-12-10 (see "Validation run" at the end).** This
candidate deliberately does not modify the production `packer/cloud-init/user-data`,
`packer/ai-vm.pkr.hcl`, or `vm.sh`; migrating those is the next step of #36.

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
  Supply the private-key path and public-key value as required Packer
  variables; the cloud-init user-data is rendered in memory from the committed
  template. Do not provide credential defaults or commit generated files.
- Render cloud-init user-data in memory from the committed template and the
  public key. Do not write rendered seed material into the repository. Never
  place a password, private key, token, or reusable credential in image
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
  add persistent UI/MCP/SSH host forwards, or reuse production browser/CLI
  state. Packer itself uses a temporary builder-managed SSH communicator forward
  during image creation; it is not retained as a VM launcher configuration.
- Keep the candidate's disk, cloud-init seed, temporary credentials, and logs
  in a dedicated disposable directory with restrictive permissions. Destroy
  temporary credentials after the recovery test and retain only non-secret
  build evidence.

## Isolated build-host prerequisites

Run this only on a disposable Linux build host with no production VM data or
credentials. Before initialization, confirm the host has:

- A Packer CLI installation and network access to the configured Ubuntu cloud
  image/checksum endpoints and the official QEMU plugin distribution.
- QEMU system emulation and image tools (`qemu-system-x86_64` and `qemu-img`).
- KVM support and permission to access `/dev/kvm`, because this template
  explicitly selects `accelerator = "kvm"`.
- An ISO creation utility such as `xorriso` or `mkisofs` for the
  cloud-init CD generated from `cd_content`.

Check prerequisites without printing credentials:

```sh
command -v packer
command -v qemu-system-x86_64
command -v qemu-img
command -v xorriso || command -v mkisofs
test -r /dev/kvm && test -w /dev/kvm
```

A missing prerequisite is a stop condition, not a reason to change the
candidate template to use a weaker or unverified build mode. The commands
above are preflight checks only; they do not initialize Packer or validate
the template.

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

- The candidate template and cloud-init template are committed, build with Packer and boot.
- See "Validation run" at the end for what passed and what is still open.
- The production image, its persistent overlay and `vm.sh` are unchanged.

## Candidate-only Packer prototype

The repository now has a separate `packer/identity-candidate.pkr.hcl` and
`packer/cloud-init/identity-candidate-user-data.tftpl`. This path:

- Requires a caller-supplied ed25519 public key and matching absolute private-key
  file path; there are no credential defaults.
- Locks the `aiuser` password, explicitly disables SSH password and
  keyboard-interactive authentication, and configures key-only operator SSH
  with passwordless sudo solely inside this disposable candidate. It removes
  the unused `ubuntu` account if present and makes the Packer build fail if
  that account remains or the SSH policy does not report as disabled.
- Creates a locked, non-login `goober-task` account with its own primary group
  and no supplementary groups. The Packer build now also fails if its UID matches
  the `aiuser` operator UID; a static regression test guards that assertion.
- Creates a small `aiuser` systemd service with CPU/memory/PID cgroup
  delegation for the validator's protected-control checks.
- Copies only the read-only identity validator into the image and waits for
  cloud-init and the delegated service to become ready.
- Writes to `images/identity-candidate/`, never the production base image.
  It does not run `scripts/provision.sh`, install the production browser/CLI
  stack, create a persistent session overlay, or mount the host source tree.

Generate the ephemeral key outside the repository and keep its directory private:

```sh
umask 077
CANDIDATE_DIR="$HOME/.cache/goober-identity-candidate"
install -d -m 0700 "$CANDIDATE_DIR"
ssh-keygen -q -t ed25519 -N '' -f "$CANDIDATE_DIR/operator_ed25519"
```

From the repository's `packer/` directory, initialize and validate the
candidate template before building. Set the key directory again in this shell:

```sh
CANDIDATE_DIR="$HOME/.cache/goober-identity-candidate"
test -f "$CANDIDATE_DIR/operator_ed25519" && test -f "$CANDIDATE_DIR/operator_ed25519.pub"
packer init identity-candidate.pkr.hcl
packer validate \
  -var "operator_ssh_public_key=$(cat "$CANDIDATE_DIR/operator_ed25519.pub")" \
  -var "operator_ssh_private_key_file=$CANDIDATE_DIR/operator_ed25519" \
  identity-candidate.pkr.hcl
test ! -e ../images/identity-candidate
packer build \
  -var "operator_ssh_public_key=$(cat "$CANDIDATE_DIR/operator_ed25519.pub")" \
  -var "operator_ssh_private_key_file=$CANDIDATE_DIR/operator_ed25519" \
  identity-candidate.pkr.hcl
```

Do not use `-force` or point the template at the production image directory.
Keep the candidate key until the console/SSH recovery exercise and validator
run are complete. Then destroy the candidate VM, overlay, image, and temporary
key directory; ordinary file deletion is not a guarantee of secure erasure on
flash storage.

After booting a fresh candidate-only overlay with a local console available,
run the validator as root:

```sh
sudo /usr/local/sbin/validate_task_identity_vm.py \
  --task-user goober-task \
  --operator-user aiuser \
  --cgroup-root /sys/fs/cgroup/system.slice/goober-identity-candidate.service
```

This candidate has no production orchestrator, browser, CLI state, task
database, or baseline store. Its pass result would validate only the account,
operator-home, placeholder source-mount, delegated-cgroup-control, procfs,
signal, and sudo checks in this minimal image. It is not a substitute for the
full protected-path matrix or end-to-end launcher/service tests.

## Validation run (2026-12-10, #36)

On a KVM host (Packer, QEMU), following the steps above with a fresh Ed25519 key kept outside the repository:

- **Build.** `packer validate` failed at first: Packer requires each `error_message` to be a full sentence
  starting with a capital letter. Fixed, with a static test. The build then passed every in-image check in
  1m46s: `ubuntu` removed, `goober-task` with nologin shell, locked, one group, UID different from `aiuser`;
  `sshd -T` reports password and keyboard-interactive auth off; the delegated cgroup service active.
- **SSH.** Booted on a fresh overlay, with only SSH forwarded and no 9p mount. Key login works, and the
  operator's `sudo -n` works. Password login is refused (`Permission denied (publickey)`). With the host key
  pinned, a connection with `StrictHostKeyChecking=yes` succeeds.
- **Identity validator.** Running the installed validator directly failed: it had no shebang, so it ran
  under `/bin/sh`. Fixed, with a static test. Run with Python, all 20 checks passed (the protected paths,
  the operator's `/proc` environ, fd and mem, the signal to the operator, no supplementary groups, the
  expected UID and GID, sudo unavailable).
- **Recovery.** Deleting `~/.ssh/authorized_keys` locked the operator out. Powering off, discarding the
  overlay and booting a fresh one from the base (checksum unchanged) restored key login, with the same
  pinned host key.
- **Not done.** Console login is impossible by design (every password is locked), so recovery means
  discarding the overlay, which loses its state, or repairing the disk offline from the host as root
  (`qemu-nbd` or libguestfs), which was not exercised. The host key is baked into the image, so every
  overlay of one build shares it. `validate_sandbox_vm.py` was not run: the candidate has no bubblewrap,
  Node or sandbox rootfs (that belongs to #33).
