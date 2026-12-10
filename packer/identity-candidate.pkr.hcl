packer {
  required_plugins {
    qemu = {
      version = ">= 1.1.0"
      source  = "github.com/hashicorp/qemu"
    }
  }
}

variable "operator_ssh_public_key" {
  type        = string
  description = "Ephemeral ed25519 public key for the disposable candidate operator."

  validation {
    condition     = can(regex("^ssh-ed25519 [A-Za-z0-9+/]{68}( .*)?$", trimspace(var.operator_ssh_public_key)))
    error_message = "The operator_ssh_public_key must contain a 68-character Ed25519 SSH wire blob."
  }
}

variable "operator_ssh_private_key_file" {
  type        = string
  description = "Absolute path to the matching ephemeral private key; never store it in the repository."

  validation {
    condition     = startswith(var.operator_ssh_private_key_file, "/") && fileexists(var.operator_ssh_private_key_file)
    error_message = "The operator_ssh_private_key_file must be an existing absolute path."
  }
}

source "qemu" "identity_candidate" {
  iso_url          = "https://cloud-images.ubuntu.com/noble/current/noble-server-cloudimg-amd64.img"
  iso_checksum     = "file:https://cloud-images.ubuntu.com/noble/current/SHA256SUMS"
  disk_image       = true
  output_directory = "${path.root}/../images/identity-candidate"
  vm_name          = "identity-candidate.qcow2"
  disk_size        = "20G"
  format           = "qcow2"
  accelerator      = "kvm"
  memory           = 4096
  cpus             = 2
  headless         = true

  cd_content = {
    "user-data" = templatefile("${path.root}/cloud-init/identity-candidate-user-data.tftpl", {
      operator_ssh_public_key = trimspace(var.operator_ssh_public_key)
    })
    "meta-data" = "instance-id: goober-identity-candidate\n"
  }
  cd_label = "cidata"
  boot_wait = "0s"

  ssh_username         = "aiuser"
  ssh_private_key_file = var.operator_ssh_private_key_file
  ssh_timeout          = "10m"
  shutdown_command     = "sudo shutdown -P now"
}

build {
  sources = ["source.qemu.identity_candidate"]

  provisioner "file" {
    source      = "${path.root}/../orchestrator/validate_task_identity_vm.py"
    destination = "/tmp/validate_task_identity_vm.py"
  }

  # Wait for cloud-init's identity and delegated-cgroup setup to finish before
  # allowing Packer to shut down the candidate image.
  provisioner "shell" {
    inline = [
      "sudo install -o root -g root -m 0755 /tmp/validate_task_identity_vm.py /usr/local/sbin/validate_task_identity_vm.py",
      "sudo rm -f /tmp/validate_task_identity_vm.py",
      "sudo cloud-init status --wait",
      "test -z \"$(getent passwd ubuntu)\"",
      "test \"$(getent passwd goober-task | cut -d: -f7)\" = /usr/sbin/nologin",
      "test \"$(sudo passwd -S goober-task | awk '{print $2}')\" = L",
      "test \"$(id -G goober-task | wc -w)\" -eq 1",
      "test \"$(id -u goober-task)\" -ne \"$(id -u aiuser)\"",
      "sudo sshd -T | grep -Fx \"passwordauthentication no\"",
      "sudo sshd -T | grep -Fx \"kbdinteractiveauthentication no\"",
      "sudo systemctl is-active --quiet goober-identity-candidate.service"
    ]
  }
}
