"""Tests for the shared credential and browser-session primitives."""
import base64
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from auth_core import (  # noqa: E402
    AuthConfigurationError,
    create_session,
    format_bearer_token,
    load_or_create_secret,
    verify_bearer_token,
    verify_csrf_token,
    verify_session,
)


class TestAuthCore(unittest.TestCase):
    def test_secret_is_created_once_with_private_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config" / "auth.json"
            first = load_or_create_secret(path)
            second = load_or_create_secret(path)
            self.assertEqual(first, second)
            self.assertEqual(len(first), 32)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)

    def test_rejects_symlinked_credential_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "target"
            target.write_text(json.dumps({"version": 1, "secret": base64.urlsafe_b64encode(b"x" * 32).decode()}))
            link = root / "auth.json"
            link.symlink_to(target)
            with self.assertRaises(AuthConfigurationError):
                load_or_create_secret(link)

    def test_rejects_insecure_existing_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "auth.json"
            path.write_text("{}")
            path.chmod(0o644)
            with self.assertRaises(AuthConfigurationError):
                load_or_create_secret(path)

    def test_bearer_token_round_trip_format(self):
        secret = b"t" * 32
        token = format_bearer_token(secret)
        self.assertTrue(verify_bearer_token(secret, token))
        with self.assertRaises(ValueError):
            format_bearer_token(b"short")

    def test_bearer_token_comparison(self):
        secret = b"s" * 32
        token = base64.urlsafe_b64encode(secret).decode().rstrip("=")
        self.assertTrue(verify_bearer_token(secret, token))
        self.assertFalse(verify_bearer_token(secret, token + "x"))
        self.assertFalse(verify_bearer_token(secret, ""))

    def test_signed_session_expiry_and_tampering(self):
        secret = b"k" * 32
        token, csrf = create_session(secret, now=1000, ttl_seconds=60)
        claims = verify_session(secret, token, now=1020)
        self.assertIsNotNone(claims)
        self.assertEqual(claims["csrf"], csrf)
        self.assertIsNone(verify_session(secret, token, now=1060))
        self.assertIsNone(verify_session(secret, token + "x", now=1020))
        self.assertTrue(verify_csrf_token(claims, csrf))
        self.assertFalse(verify_csrf_token(claims, "wrong"))


if __name__ == "__main__":
    unittest.main()
