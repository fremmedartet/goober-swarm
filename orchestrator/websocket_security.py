"""Same-origin checks for browser-only WebSocket endpoints."""
from urllib.parse import urlsplit


def websocket_origin_is_same_origin(origin: str, host: str, scheme: str) -> bool:
    """Return whether a WebSocket Origin matches its HTTP Host and transport scheme.

    Browser terminal access is same-origin only. Missing, opaque, malformed, credentialed,
    or cross-origin Origin values fail closed. Non-browser callers should use another interface.
    """
    if not isinstance(origin, str) or not isinstance(host, str) or not host:
        return False
    if scheme not in ("ws", "wss"):
        return False
    try:
        parsed = urlsplit(origin)
        # Accessing .port also validates malformed ports.
        _ = parsed.port
    except ValueError:
        return False
    expected_scheme = "https" if scheme == "wss" else "http"
    if parsed.scheme != expected_scheme or not parsed.netloc:
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        return False
    if any(ch.isspace() for ch in host) or "@" in host:
        return False
    return parsed.netloc.casefold() == host.casefold()
