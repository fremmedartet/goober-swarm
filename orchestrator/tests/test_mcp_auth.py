"""Dependency-light tests for the standalone MCP bearer boundary."""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from auth_core import format_bearer_token, load_or_create_secret
from mcp_auth import MCPBearerAuth


class TestMCPBearerAuth(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "config" / "auth.json"
        self.secret = load_or_create_secret(self.path)
        self.old_path = os.environ.get("GOOBER_AUTH_FILE")
        os.environ["GOOBER_AUTH_FILE"] = str(self.path)
        self.called = False

        async def app(scope, receive, send):
            self.called = True
            await send({"type": "http.response.start", "status": 204, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        self.middleware = MCPBearerAuth(app)

    def tearDown(self):
        if self.old_path is None:
            os.environ.pop("GOOBER_AUTH_FILE", None)
        else:
            os.environ["GOOBER_AUTH_FILE"] = self.old_path
        self.tmp.cleanup()

    def request(self, headers):
        sent = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        scope = {"type": "http", "method": "POST", "path": "/mcp", "headers": headers}
        asyncio.run(self.middleware(scope, receive, send))
        return sent

    def test_valid_bearer_reaches_mcp_app(self):
        token = format_bearer_token(self.secret)
        sent = self.request([(b"authorization", ("Bearer " + token).encode())])
        self.assertTrue(self.called)
        self.assertEqual(sent[0]["status"], 204)

    def test_missing_invalid_and_duplicate_authorization_rejected(self):
        token = format_bearer_token(self.secret)
        for headers in (
            [],
            [(b"authorization", b"Basic abc")],
            [(b"authorization", b"Bearer wrong")],
            [(b"authorization", ("Bearer " + token).encode()),
             (b"authorization", ("Bearer " + token).encode())],
        ):
            self.called = False
            sent = self.request(headers)
            self.assertFalse(self.called)
            self.assertEqual(sent[0]["status"], 401)
            self.assertIn((b"cache-control", b"no-store"), sent[0]["headers"])
            self.assertIn((b"www-authenticate", b'Bearer realm="goober-mcp"'), sent[0]["headers"])


if __name__ == "__main__":
    unittest.main()
