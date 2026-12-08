"""Tests for same-origin browser WebSocket admission."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from websocket_security import websocket_origin_is_same_origin  # noqa: E402


class TestWebSocketOrigin(unittest.TestCase):
    def test_accepts_matching_local_and_tailnet_origins(self):
        self.assertTrue(websocket_origin_is_same_origin(
            "http://127.0.0.1:5700", "127.0.0.1:5700", "ws"))
        self.assertTrue(websocket_origin_is_same_origin(
            "https://goober-swarm.example.ts.net:5700", "goober-swarm.example.ts.net:5700", "wss"))
        self.assertTrue(websocket_origin_is_same_origin(
            "http://localhost:5700", "LOCALHOST:5700", "ws"))

    def test_rejects_missing_opaque_and_cross_origin_values(self):
        for origin in (None, "", "null", "https://evil.example", "http://127.0.0.1:5762"):
            with self.subTest(origin=origin):
                self.assertFalse(websocket_origin_is_same_origin(origin, "127.0.0.1:5700", "ws"))

    def test_rejects_malformed_or_non_origin_urls(self):
        for origin in ("http://user@127.0.0.1:5700", "http://127.0.0.1:bad",
                       "http://127.0.0.1:5700/path", "http://127.0.0.1:5700/?x=1",
                       "ftp://127.0.0.1:5700"):
            with self.subTest(origin=origin):
                self.assertFalse(websocket_origin_is_same_origin(origin, "127.0.0.1:5700", "ws"))

    def test_requires_valid_host_and_websocket_scheme(self):
        self.assertFalse(websocket_origin_is_same_origin("http://localhost", "", "ws"))
        self.assertFalse(websocket_origin_is_same_origin("http://localhost", "localhost", "http"))
        self.assertFalse(websocket_origin_is_same_origin("http://localhost", "local host", "ws"))
        self.assertFalse(websocket_origin_is_same_origin("http://localhost", "localhost", "wss"))


if __name__ == "__main__":
    unittest.main()
