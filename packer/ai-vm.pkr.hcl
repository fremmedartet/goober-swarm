packer {
  required_plugins {
    qemu = {
      version = ">= 1.1.0"
      source  = "github.com/hashicorp/qemu"
    }
  }
}

source "qemu" "ai_base" {
  iso_url          = "https://cloud-images.ubuntu.com/noble/current/noble-server-cloudimg-amd64.img"
  iso_checksum     = "file:https://cloud-images.ubuntu.com/noble/current/SHA256SUMS"
  disk_image       = true
  output_directory = "../images/base"
  vm_name          = "base-ai.qcow2"
  disk_size        = "35G"
  format           = "qcow2"
  accelerator      = "kvm"
  memory           = 6144
  cpus             = 4
  headless         = true

  cd_files         = ["cloud-init/user-data", "cloud-init/meta-data"]
  cd_label         = "cidata"
  boot_wait        = "0s"

  ssh_username     = "aiuser"
  ssh_password     = "aiuser"
  ssh_timeout      = "5m"
  shutdown_command = "echo 'aiuser' | sudo -S shutdown -P now"
}

build {
  sources = ["source.qemu.ai_base"]

  provisioner "shell" {
    script = "../scripts/provision.sh"
  }
}
