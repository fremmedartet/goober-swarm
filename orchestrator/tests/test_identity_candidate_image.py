"""Static safety assertions for the disposable identity candidate image inputs."""
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]


class TestIdentityCandidateImageInputs(unittest.TestCase):
    def test_candidate_template_requires_ephemeral_operator_key(self):
        template = (ROOT / "packer/identity-candidate.pkr.hcl").read_text()
        self.assertIn('variable "operator_ssh_public_key"', template)
        self.assertIn('variable "operator_ssh_private_key_file"', template)
        self.assertIn('can(regex("^ssh-ed25519 [A-Za-z0-9+/]{68}( .*)?$", trimspace(var.operator_ssh_public_key)))', template)
        self.assertIn("fileexists(var.operator_ssh_private_key_file)", template)
        self.assertIn('ssh_private_key_file = var.operator_ssh_private_key_file', template)
        self.assertNotIn('password =', template.lower())

    def test_ssh_public_key_regex_requires_ed25519_wire_blob_length(self):
        import re

        template = (ROOT / "packer/identity-candidate.pkr.hcl").read_text()
        match = re.search(r'can\(regex\("([^"]+)"', template)
        self.assertIsNotNone(match)
        pattern = match.group(1)

        # The Ed25519 SSH wire blob is 51 bytes (68 Base64 characters).
        # This checks textual length only, not key decoding or keypair matching.
        valid_key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAABAgMEBQYHCAkKCwwNDg8QERITFBUWFxgZGhscHR4f"
        self.assertIsNotNone(re.fullmatch(pattern, valid_key))
        self.assertIsNotNone(re.fullmatch(pattern, valid_key + " candidate"))

        for invalid in (
            "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQ",
            "ssh-ed25519 ",
            "ssh-ed25519 AAAA*",
            "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIEdpc3Bvc2FibGUtZml4dHVyZS1vbmx5",
            "ssh-ed25519 AAAA\\nssh-ed25519 AAAA",
        ):
            with self.subTest(invalid=invalid):
                self.assertIsNone(re.fullmatch(pattern, invalid.strip()))

    def test_validation_messages_satisfy_packer_sentence_rule(self):
        # Packer refuses to parse a template whose variable validation error_message is not a full
        # sentence: it must start with an uppercase letter and end with a period or question mark.
        import re

        for name in ("identity-candidate.pkr.hcl", "ai-vm.pkr.hcl"):
            template = (ROOT / "packer" / name).read_text()
            for message in re.findall(r'error_message\s*=\s*"([^"]*)"', template):
                with self.subTest(template=name, message=message):
                    self.assertRegex(message, r"^[A-Z].*[.?]$")

    def test_installed_validator_runs_as_python(self):
        # The candidate installs the validator 0755 and the docs run it directly, so it needs a shebang
        # (without one the kernel hands it to /bin/sh, which fails on the docstring).
        first_line = (ROOT / "orchestrator/validate_task_identity_vm.py").read_text().splitlines()[0]
        self.assertEqual(first_line, "#!/usr/bin/env python3")

    def test_candidate_output_and_provisioning_are_isolated(self):
        template = (ROOT / "packer/identity-candidate.pkr.hcl").read_text()
        self.assertIn('output_directory = "${path.root}/../images/identity-candidate"', template)
        self.assertNotIn("scripts/provision.sh", template)
        self.assertNotIn("session-overlay.qcow2", template)
        self.assertNotIn("base-ai.qcow2", template)
        self.assertIn("validate_task_identity_vm.py", template)

    def test_cloud_init_locks_password_and_disables_password_ssh(self):
        config = (ROOT / "packer/cloud-init/identity-candidate-user-data.tftpl").read_text()
        self.assertIn("lock_passwd: true", config)
        self.assertIn("ssh_pwauth: false", config)
        self.assertIn("PasswordAuthentication no", config)
        self.assertIn("KbdInteractiveAuthentication no", config)
        self.assertIn("disable_root: true", config)
        self.assertIn("${operator_ssh_public_key}", config)
        self.assertNotIn("\n  passwd:", config)
        self.assertNotIn("chpasswd:", config)

    def test_task_identity_is_locked_and_non_login(self):
        config = (ROOT / "packer/cloud-init/identity-candidate-user-data.tftpl").read_text()
        self.assertIn("--shell /usr/sbin/nologin goober-task", config)
        self.assertIn("[passwd, -l, goober-task]", config)
        self.assertIn("--user-group", config)
        template = (ROOT / "packer/identity-candidate.pkr.hcl").read_text()
        self.assertIn('id -u goober-task)', template)
        self.assertIn('id -u aiuser)', template)
        self.assertIn(' -ne ', template)
        self.assertNotIn("goober-task ALL=", config)
        self.assertIn("userdel --remove ubuntu", config)

    def test_candidate_has_only_private_delegated_cgroup_service(self):
        config = (ROOT / "packer/cloud-init/identity-candidate-user-data.tftpl").read_text()
        self.assertIn("Delegate=cpu memory pids", config)
        self.assertIn("User=aiuser", config)
        self.assertIn("goober-identity-candidate.service", config)


if __name__ == "__main__":
    unittest.main()
