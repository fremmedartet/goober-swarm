"""Static checks for the slimmer VM image (#61): minimal base, no docs, no leftover caches, trimmed and compressed."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]


class TestImageSize(unittest.TestCase):
    def setUp(self):
        self.template = (ROOT / "packer/ai-vm.pkr.hcl").read_text()
        self.prov = (ROOT / "scripts/provision.sh").read_text()
        self.finalize = (ROOT / "scripts/finalize-image.sh").read_text()

    def test_minimal_base_image_with_its_own_checksums(self):
        base = "https://cloud-images.ubuntu.com/minimal/releases/noble/release/"
        self.assertIn(f'iso_url          = "{base}ubuntu-24.04-minimal-cloudimg-amd64.img"', self.template)
        self.assertIn(f'iso_checksum     = "file:{base}SHA256SUMS"', self.template)
        self.assertNotIn("noble-server-cloudimg", self.template)

    def test_build_uses_host_cpu_and_writes_a_trimmed_compressed_image(self):
        self.assertIn('qemuargs         = [["-cpu", "host"]]', self.template)
        for line in ('disk_discard       = "unmap"', 'disk_detect_zeroes = "unmap"', "disk_compression   = true"):
            self.assertIn(line, self.template)
        self.assertIn("fstrim -av", self.finalize)
        self.assertLess(self.finalize.index("fstrim -av"), self.finalize.index("shutdown -P now"))

    def test_docs_are_excluded_before_any_install(self):
        exclude = self.prov.index("/etc/dpkg/dpkg.cfg.d/01-goober-nodoc")
        first_install = self.prov.index("apt-get install")
        self.assertLess(exclude, first_install)
        for rule in ("path-exclude=/usr/share/doc/*", "path-include=/usr/share/doc/*/copyright",
                     "path-exclude=/usr/share/man/*", "path-exclude=/usr/share/locale/*"):
            self.assertIn(rule, self.prov)

    def test_snapd_is_purged_and_caches_are_cleared_last(self):
        self.assertIn("apt-get purge -y --auto-remove snapd", self.prov)
        cleanup = self.prov.index("sudo rm -rf /var/lib/apt/lists/* /root/.npm")
        self.assertGreater(cleanup, self.prov.rindex("npm install -g"))
        self.assertGreater(cleanup, self.prov.rindex("apt-get install"))

    def test_every_cli_stays_preinstalled(self):
        # #61: smaller, but no install-on-first-use. The missing-CLI check list must still be there.
        self.assertIn("MISSING CLI", self.prov)


if __name__ == "__main__":
    unittest.main()
