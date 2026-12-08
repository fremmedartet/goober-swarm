"""Dependency-light tests for browser authentication helpers."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from auth_core import create_session, format_bearer_token, load_or_create_secret
from auth_http import credential_path, request_is_same_origin, session_claims, csrf_request_is_valid


class TestAuthHTTPHelpers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "config" / "auth.json"
        self.secret = load_or_create_secret(self.path)
        self.old_path = os.environ.get("GOOBER_AUTH_FILE")
        os.environ["GOOBER_AUTH_FILE"] = str(self.path)

    def tearDown(self):
        if self.old_path is None:
            os.environ.pop("GOOBER_AUTH_FILE", None)
        else:
            os.environ["GOOBER_AUTH_FILE"] = self.old_path
        self.tmp.cleanup()

    def request(self, origin="http://testserver", cookie=""):
        return SimpleNamespace(
            headers={"origin": origin, "host": "testserver", "x-csrf-token": ""},
            url=SimpleNamespace(scheme="http"),
            cookies={"goober_session": cookie},
        )

    def test_credential_path_override(self):
        self.assertEqual(credential_path(), self.path)

    def test_same_origin_rejects_missing_and_cross_origin(self):
        self.assertTrue(request_is_same_origin(self.request()))
        self.assertFalse(request_is_same_origin(self.request(origin="https://evil.example")))
        self.assertFalse(request_is_same_origin(self.request(origin="")))
        self.assertFalse(request_is_same_origin(self.request(origin="null")))

    def test_session_claims_and_csrf(self):
        session, csrf = create_session(self.secret)
        request = self.request(cookie=session)
        claims = session_claims(request)
        self.assertIsNotNone(claims)
        request.headers["x-csrf-token"] = csrf
        self.assertTrue(csrf_request_is_valid(request, claims))
        request.headers["x-csrf-token"] = "wrong"
        self.assertFalse(csrf_request_is_valid(request, claims))
        self.assertFalse(csrf_request_is_valid(request, None))

    def test_invalid_session_fails_closed(self):
        self.assertIsNone(session_claims(self.request(cookie="tampered")))
        self.assertIsNone(session_claims(self.request(cookie="")))


if __name__ == "__main__":
    unittest.main()
