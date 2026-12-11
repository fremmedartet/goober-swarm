"""The goober-link daemon's socket (#35): only the daemon's UID gets through, framing limits, stale socket handling,
and the provisioning that gives the daemon its own user. Real Unix sockets in a temporary folder; stdlib only."""
import asyncio
import json
import os
import socket
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import link_socket  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


class TestLinkSocket(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "link.sock"

    def tearDown(self):
        self.tmp.cleanup()

    async def _session(self, expected_uid, client_lines, read_reply=True):
        """Start the server, connect as this process, send lines; return (what the handler got, what came back)."""
        got, logs = [], []

        async def handler(conn):
            await conn.accept()
            got.append(("peer", conn.peer[1]))
            while True:
                try:
                    text = await conn.receive_text()
                except (ConnectionError, UnicodeDecodeError) as exc:
                    got.append(("closed", type(exc).__name__)); return
                got.append(("msg", text))
                await conn.send_text(json.dumps({"t": "ack", "n": len(got)}))

        server = await link_socket.serve(handler, path=self.path, expected_uid=expected_uid, log=logs.append)
        reader, writer = await asyncio.open_unix_connection(str(self.path), limit=link_socket.MAX_LINE * 2)
        replies = []
        for line in client_lines:
            try:
                writer.write(line)
                await writer.drain()
                if read_reply:
                    replies.append(await asyncio.wait_for(reader.readline(), 2))
            except asyncio.TimeoutError:
                replies.append(b"<timeout>")
            except ConnectionResetError:
                replies.append(b"")  # the server hung up on us: same as a clean close
        writer.close()
        await asyncio.sleep(0.1)
        server.close()
        await server.wait_closed()
        return got, replies, logs

    def test_the_daemon_uid_is_accepted(self):
        got, replies, _ = asyncio.run(self._session(os.getuid(), [b'{"t":"hello","id":"x"}\n']))
        self.assertEqual(got[0], ("peer", os.getuid()))
        self.assertEqual(got[1], ("msg", '{"t":"hello","id":"x"}'))
        self.assertEqual(json.loads(replies[0]), {"t": "ack", "n": 2})

    def test_any_other_uid_is_closed_before_reading(self):
        got, replies, logs = asyncio.run(self._session(os.getuid() + 12345, [b'{"t":"hello","id":"spoofed"}\n']))
        self.assertEqual(got, [], "the handler never sees an unauthenticated peer")
        self.assertEqual(replies, [b""], "the connection is closed")
        self.assertIn("refused a connection", logs[0])

    def test_missing_daemon_user_refuses_everyone(self):
        os.environ["GOOBER_LINK_USER"] = "no-such-user-goober-test"
        try:
            self.assertIsNone(link_socket.daemon_uid())
            got, replies, _ = asyncio.run(self._session(None, [b'{"t":"hello"}\n']))
        finally:
            os.environ.pop("GOOBER_LINK_USER", None)
        self.assertEqual(got, [])

    def test_too_long_line_ends_the_connection(self):
        line = b'"' + b"a" * (link_socket.MAX_LINE + 10) + b'"\n'
        got, _, _ = asyncio.run(self._session(os.getuid(), [line], read_reply=False))
        self.assertIn(("closed", "ConnectionError"), got)
        self.assertFalse(any(kind == "msg" for kind, _ in got))

    def test_invalid_utf8_ends_the_connection(self):
        got, _, _ = asyncio.run(self._session(os.getuid(), [b"\xff\xfe\n"], read_reply=False))
        self.assertIn(("closed", "UnicodeDecodeError"), got)

    def test_send_refuses_embedded_newlines(self):
        conn = link_socket.LineConnection(None, None, (0, 0, 0))
        with self.assertRaises(ValueError):
            asyncio.run(conn.send_text('{"a":"b"}\n{"t":"injected"}'))

    def test_socket_is_replaced_but_other_files_are_not(self):
        s = socket.socket(socket.AF_UNIX)
        s.bind(str(self.path)); s.close()                       # a stale socket from an earlier run
        link_socket.prepare_socket_path(self.path)
        self.assertFalse(self.path.exists())
        self.path.write_text("not a socket")
        with self.assertRaises(RuntimeError):
            link_socket.prepare_socket_path(self.path)
        self.assertEqual(self.path.read_text(), "not a socket")

    def test_socket_mode_leaves_access_to_the_directory(self):
        async def run():
            server = await link_socket.serve(lambda conn: asyncio.sleep(0), path=self.path, expected_uid=os.getuid())
            mode = stat.S_IMODE(os.stat(self.path).st_mode)
            server.close(); await server.wait_closed()
            return mode
        self.assertEqual(asyncio.run(run()), 0o666)

    def test_default_path_and_user(self):
        os.environ.pop("GOOBER_LINK_SOCKET", None)
        self.assertEqual(link_socket.socket_path(), Path("/run/goober/link.sock"))
        self.assertEqual(link_socket.DEFAULT_USER, "goober-link")


class TestLinkProvisioning(unittest.TestCase):
    def setUp(self):
        self.prov = (ROOT / "scripts/provision.sh").read_text()
        self.unit = self.prov.split("goober-link.service >/dev/null", 1)[1].split("INNER_EOF", 1)[0]

    def test_daemon_has_its_own_locked_down_user(self):
        self.assertIn("useradd --system --no-create-home --home-dir /var/lib/goober-link --shell /usr/sbin/nologin goober-link",
                      self.prov)
        for line in ("User=goober-link", "StateDirectory=goober-link", "StateDirectoryMode=0700", "NoNewPrivileges=yes",
                     "CapabilityBoundingSet=", "ProtectSystem=strict", "ProtectHome=yes", "PrivateTmp=yes"):
            self.assertIn(line, self.unit)
        self.assertNotIn("User=aiuser", self.unit)
        self.assertNotIn("/home/aiuser", self.unit)

    def test_daemon_uses_the_socket_and_its_own_key(self):
        self.assertIn("--key /var/lib/goober-link/link.key --socket /run/goober/link.sock", self.unit)
        self.assertIn('echo "d /run/goober 0750 aiuser goober-link -" | sudo tee /etc/tmpfiles.d/goober.conf', self.prov)

    def test_websocket_route_is_gone(self):
        main = (ROOT / "orchestrator/main.py").read_text()
        self.assertNotIn("/ws/link", main)
        self.assertIn("link_socket.serve(verse.serve", main)
        daemon = (ROOT / "link/src/daemon.rs").read_text()
        self.assertIn("UnixStream::connect", daemon)
        self.assertNotIn("connect_async", daemon)

    def test_build_refuses_a_daemon_running_as_aiuser(self):
        finalize = (ROOT / "scripts/finalize-image.sh").read_text()
        self.assertIn('fail "goober-link does not run as goober-link"', finalize)


if __name__ == "__main__":
    unittest.main()
