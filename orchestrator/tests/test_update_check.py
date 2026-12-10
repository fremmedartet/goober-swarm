"""#31: opt-in update check. Stored sample JSON only: no network."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import update_check as U  # noqa: E402

REL = json.dumps({"tag_name": "v2.9.0", "html_url": "https://github.com/goober-swarm/goober-swarm/releases/tag/v2.9.0"})


class UpdateCheck(unittest.TestCase):
    def make(self, version="v2.8.0", fetch=lambda url: REL):
        self.urls = []
        def fetcher(url):
            self.urls.append(url)
            return fetch(url)
        return U.UpdateChecker(Path(tempfile.mkdtemp()) / "u.json", fetcher=fetcher, version=lambda: version,
                               repo="goober-swarm/goober-swarm")

    def test_off_by_default_and_makes_no_request(self):
        c = self.make()
        self.assertFalse(c.enabled)
        self.assertEqual(c.check()["status"], "off")
        self.assertEqual(self.urls, [])

    def test_setting_persists_and_validates(self):
        c = self.make()
        c.set_enabled(True)
        self.assertTrue(U.UpdateChecker(c.path).enabled)
        with self.assertRaises(ValueError):
            c.set_enabled("yes")

    def test_update_available_and_up_to_date(self):
        c = self.make(); c.set_enabled(True)
        r = c.check()
        self.assertEqual((r["status"], r["latest"]), ("update available", "v2.9.0"))
        self.assertTrue(r["url"].startswith("https://github.com/goober-swarm/goober-swarm/"))
        self.assertEqual(self.urls, ["https://api.github.com/repos/goober-swarm/goober-swarm/releases/latest"])
        for v in ("v2.9.0", "v2.9.0-4-gabc1234", "v3.0", "2.10.1"):
            c = self.make(version=v); c.set_enabled(True)
            self.assertEqual(c.check()["status"], "up to date", v)
        c = self.make(version="abc1234"); c.set_enabled(True)
        self.assertEqual(c.check()["status"], "unknown version")

    def test_errors_are_couldnt_check_never_raise(self):
        def boom(url): raise OSError("network down")
        for fetch in (boom, lambda u: b"{nope", lambda u: json.dumps({"tag_name": "latest"}), lambda u: b"[]",
                      lambda u: b"x" * (U.MAX_BYTES + 1), lambda u: None):
            c = self.make(fetch=fetch); c.set_enabled(True)
            r = c.check()
            self.assertEqual(r["status"], "couldn't check")
            self.assertEqual(c.status()["last"]["status"], "couldn't check")

    def test_foreign_release_links_are_dropped(self):
        c = self.make(fetch=lambda u: json.dumps({"tag_name": "v9.0.0", "html_url": "https://evil.example/x"}))
        c.set_enabled(True)
        self.assertEqual(c.check()["url"], "")

    def test_parse_version_and_running_version(self):
        self.assertEqual(U.parse_version("v2.8.0-3-gabc123-dirty"), (2, 8, 0, 3))
        self.assertIsNone(U.parse_version("v2.8.0; rm -rf /"))
        with mock.patch.dict(U.os.environ, {"GOOBER_VERSION": "v1.2.3"}):
            self.assertEqual(U.running_version(), "v1.2.3")
        with mock.patch.dict(U.os.environ, {"GOOBER_VERSION": ""}), \
                mock.patch.object(U, "HERE", Path(tempfile.mkdtemp())):
            fake = lambda *a, **k: subprocess.CompletedProcess(a, 0, "v2.8.0-1-gdeadbee\n", "")
            self.assertEqual(U.running_version(run=fake), "v2.8.0-1-gdeadbee")
            self.assertEqual(U.running_version(run=lambda *a, **k: (_ for _ in ()).throw(OSError())), "")


if __name__ == "__main__":
    unittest.main()
