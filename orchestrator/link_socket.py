"""The goober-link daemon's connection to the orchestrator (#35): a Unix socket authenticated by the kernel.

The daemon runs as its own `goober-link` user and connects to /run/goober/link.sock. The directory is
aiuser:goober-link 0750, so only those two users can reach the socket at all, and for every connection the kernel
reports the peer's real UID (SO_PEERCRED): only `goober-link` is accepted. Nothing the peer *says* about itself counts,
so a Goober (running as aiuser) can't pose as the daemon and inject "messages from friends".

Messages are the same JSON objects as before, one per line (UTF-8, at most MAX_LINE bytes). A longer line or invalid
UTF-8 ends the connection.

Known limit until #33: the Goobers share aiuser with the orchestrator, so one could replace the socket and pose as
the orchestrator towards the daemon. That gives it nothing it doesn't already have as aiuser. #33 moves Goobers to their
own user, which can't enter /run/goober.
"""
import asyncio
import os
import pwd
import socket
import stat
import struct
from pathlib import Path
from typing import Awaitable, Callable, Optional

DEFAULT_SOCKET = "/run/goober/link.sock"
DEFAULT_USER = "goober-link"
MAX_LINE = 1024 * 1024  # the daemon's messages are at most 256 KiB of JSON; leave room, but bound memory


def socket_path() -> Path:
    return Path(os.environ.get("GOOBER_LINK_SOCKET", "").strip() or DEFAULT_SOCKET)


def daemon_uid() -> Optional[int]:
    """The UID the daemon must run as, or None when that user doesn't exist (then nobody is accepted)."""
    name = os.environ.get("GOOBER_LINK_USER", "").strip() or DEFAULT_USER
    try:
        return pwd.getpwnam(name).pw_uid
    except KeyError:
        return None


def peer_credentials(sock) -> tuple:
    """(pid, uid, gid) of the process at the other end of a connected Unix socket, from the kernel."""
    fmt = "3i"
    raw = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize(fmt))
    return struct.unpack(fmt, raw)


class LineConnection:
    """What Verse.serve expects from a connection (accept / receive_text / send_text), over newline-delimited JSON."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer: tuple):
        self.reader, self.writer, self.peer = reader, writer, peer
        self._lock = asyncio.Lock()

    async def accept(self):
        pass  # the kernel already authenticated the peer before this object exists

    async def receive_text(self) -> str:
        try:
            line = await self.reader.readuntil(b"\n")
        except asyncio.IncompleteReadError as exc:
            raise ConnectionError("link closed") from exc
        except asyncio.LimitOverrunError as exc:
            raise ConnectionError("link message too long") from exc
        return line[:-1].decode("utf-8")  # invalid UTF-8 raises and ends the connection

    async def send_text(self, text: str):
        data = text.encode("utf-8")
        if b"\n" in data or len(data) >= MAX_LINE:
            raise ValueError("a link message must be one line under the size limit")
        async with self._lock:
            self.writer.write(data + b"\n")
            await self.writer.drain()

    def close(self):
        self.writer.close()


def prepare_socket_path(path: Path):
    """Remove a stale socket from an earlier run. Anything else at the path (a regular file, a directory) is left alone
    and binding fails: never delete what isn't ours."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    if stat.S_ISSOCK(info.st_mode) or stat.S_ISLNK(info.st_mode):
        os.unlink(path)
    else:
        raise RuntimeError(f"{path} exists and is not a socket")


async def serve(handler: Callable[[LineConnection], Awaitable[None]], path: Optional[Path] = None,
                expected_uid: Optional[int] = None, log=lambda *a: None) -> asyncio.AbstractServer:
    """Listen on the link socket. Each connection whose peer UID is the daemon's is handed to `handler`; any other
    peer is closed at once, before a single byte is read."""
    path = Path(path or socket_path())
    want = daemon_uid() if expected_uid is None else expected_uid

    async def on_connect(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        sock = writer.get_extra_info("socket")
        try:
            peer = peer_credentials(sock)
        except OSError:
            peer = (0, -1, -1)
        if want is None or peer[1] != want:
            log(f"Gooberverse link: refused a connection from uid {peer[1]} (pid {peer[0]}): not the goober-link daemon")
            writer.close()
            return
        conn = LineConnection(reader, writer, peer)
        try:
            await handler(conn)
        finally:
            conn.close()

    prepare_socket_path(path)
    server = await asyncio.start_unix_server(on_connect, path=str(path), limit=MAX_LINE)
    # The directory decides who may connect (aiuser:goober-link 0750); the socket itself is open to them.
    os.chmod(path, 0o666)
    return server
