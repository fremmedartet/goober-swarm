"""Static contract checks for the simple mobile view (static/mobile.html, served at /m)."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class MobileUIContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (ROOT / "static" / "mobile.html").read_text()

    def test_served_at_m_and_linked_from_full_app(self):
        self.assertIn('@app.get("/m"', (ROOT / "main.py").read_text())
        self.assertIn('href="/m"', (ROOT / "static" / "index.html").read_text())

    def test_has_conversation_and_tasks_screens_with_chatter_toggle(self):
        for needle in ('id="s-chat"', 'id="s-tasks"', 'id="chatter"', "function setChatter(", "function kindOf("):
            self.assertIn(needle, self.html)

    def test_uses_authenticated_endpoints_and_csrf(self):
        for endpoint in ("/api/auth/session", "/api/auth/login", "/api/status", "/api/tasks", "/messages?since=", "/api/runs/"):
            self.assertIn(endpoint, self.html)
        self.assertIn("X-CSRF-Token", self.html)

    def test_phone_friendly(self):
        self.assertIn('name="viewport"', self.html)
        self.assertIn("safe-area-inset-bottom", self.html)


if __name__ == "__main__":
    unittest.main()
