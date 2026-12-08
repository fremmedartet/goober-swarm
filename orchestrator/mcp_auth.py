"""Bearer authentication boundary for the standalone MCP HTTP application.

Wraps the combined Streamable HTTP and legacy SSE ASGI app. Every HTTP request,
including SSE message posts and session requests, must carry the operator bearer token.
"""
import json

from auth_core import load_or_create_secret, verify_bearer_token
from auth_http import credential_path


class MCPBearerAuth:
    """Small ASGI wrapper that fails closed before dispatching to MCP transports."""

    def __init__(self, app):
        self.app = app

    @staticmethod
    def _authorized(scope):
        values = [value for key, value in scope.get("headers", []) if key.lower() == b"authorization"]
        if len(values) != 1:
            return False
        try:
            header = values[0].decode("ascii")
        except UnicodeDecodeError:
            return False
        scheme, separator, token = header.partition(" ")
        if not separator or scheme.casefold() != "bearer" or not token or token.strip() != token:
            return False
        if len(token) > 128:
            return False
        try:
            secret = load_or_create_secret(credential_path())
        except (OSError, RuntimeError, ValueError):
            return False
        return verify_bearer_token(secret, token)

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        if self._authorized(scope):
            await self.app(scope, receive, send)
            return

        body = json.dumps({"error": "unauthorized", "error_description": "Valid bearer token required"}).encode()
        headers = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("ascii")),
            (b"cache-control", b"no-store"),
            (b"www-authenticate", b'Bearer realm="goober-mcp"'),
        ]
        await send({"type": "http.response.start", "status": 401, "headers": headers})
        await send({"type": "http.response.body", "body": body})
