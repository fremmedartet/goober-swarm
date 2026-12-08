"""Tests for browser login/session endpoint behavior."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI
from fastapi.testclient import TestClient
from auth_core import format_bearer_token, load_or_create_secret
from auth_http import create_auth_router


class TestAuthHTTP(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "config" / "auth.json"
        self.secret = load_or_create_secret(self.path)
        self.old_path = os.environ.get("GOOBER_AUTH_FILE")
        os.environ["GOOBER_AUTH_FILE"] = str(self.path)
        app = FastAPI()
        app.include_router(create_auth_router())
        self.client = TestClient(app)

    def tearDown(self):
        if self.old_path is None:
            os.environ.pop("GOOBER_AUTH_FILE", None)
        else:
            os.environ["GOOBER_AUTH_FILE"] = self.old_path
        self.tmp.cleanup()

    def test_login_sets_http_only_strict_cookie_and_csrf(self):
        response = self.client.post("/api/auth/login", json={"token": format_bearer_token(self.secret)},
                                    headers={"Origin": "http://testserver"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["authenticated"])
        self.assertTrue(response.json()["csrf_token"])
        cookie = response.headers["set-cookie"].lower()
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=strict", cookie)
        self.assertIn("path=/", cookie)
        self.assertIn("max-age=3600", cookie)

    def test_login_rejects_bad_token_and_cross_origin(self):
        bad = self.client.post("/api/auth/login", json={"token": "wrong"},
                               headers={"Origin": "http://testserver"})
        self.assertEqual(bad.status_code, 401)
        cross = self.client.post("/api/auth/login", json={"token": format_bearer_token(self.secret)},
                                 headers={"Origin": "https://evil.example"})
        self.assertEqual(cross.status_code, 403)

    def test_session_restore_and_logout(self):
        login = self.client.post("/api/auth/login", json={"token": format_bearer_token(self.secret)},
                                 headers={"Origin": "http://testserver"})
        self.assertEqual(login.status_code, 200)
        restored = self.client.get("/api/auth/session")
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(restored.json()["csrf_token"], login.json()["csrf_token"])
        logout = self.client.post("/api/auth/logout", headers={"Origin": "http://testserver"})
        self.assertEqual(logout.status_code, 200)
        self.assertEqual(self.client.get("/api/auth/session").status_code, 401)

    def test_login_requires_origin(self):
        response = self.client.post("/api/auth/login", json={"token": format_bearer_token(self.secret)})
        self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
