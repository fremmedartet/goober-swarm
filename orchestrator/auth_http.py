"""Browser login/session endpoints; route protection is integrated separately and must be complete before deployment claims auth."""
import asyncio
import json
import os
import time
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit

from auth_core import (MAX_SESSION_SECONDS, AuthConfigurationError, create_session, hash_password, load_or_create_secret,
                       load_password, password_problem, session_key, store_password, verify_bearer_token,
                       verify_csrf_token, verify_password, verify_session)

SESSION_COOKIE = "goober_session"
SESSION_TTL_SECONDS = MAX_SESSION_SECONDS  # #62: 30 days

# First-visit password setup (#62) is accepted only from the computer running the VM. QEMU's user networking delivers
# the host's forwarded connections from 10.0.2.2; the tailnet (tailscale serve), Goobers and the VM's Chrome all arrive
# over loopback or a tailnet address. GOOBER_SETUP_HOSTS overrides the list (comma-separated) for other setups.
DEFAULT_SETUP_HOSTS = ("10.0.2.2",)
# Any of these means a proxy is involved, and uvicorn may have rewritten the client address from it: never set up then.
FORWARDING_HEADERS = ("x-forwarded-for", "forwarded", "x-real-ip", "x-forwarded-host", "x-forwarded-proto",
                      "tailscale-user-login")

FAILURE_WINDOW_SECONDS = 15 * 60
FAILURES_PER_CLIENT = 10
FAILURES_TOTAL = 50


def credential_path():
    configured = os.environ.get("GOOBER_AUTH_FILE", "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".config" / "goober" / "auth.json"


def password_path():
    configured = os.environ.get("GOOBER_PASSWORD_FILE", "").strip()
    if configured:
        return Path(configured).expanduser()
    return credential_path().with_name("password.json")


def setup_hosts():
    configured = os.environ.get("GOOBER_SETUP_HOSTS", "").strip()
    return tuple(h.strip() for h in configured.split(",") if h.strip()) if configured else DEFAULT_SETUP_HOSTS


def client_host(request) -> str:
    client = getattr(request, "client", None)
    return getattr(client, "host", "") or ""


def setup_allowed_from(request) -> bool:
    """True only for a direct (unproxied) connection from the VM's host computer."""
    if any(name in request.headers for name in FORWARDING_HEADERS):
        return False
    return client_host(request) in setup_hosts()


class FailureThrottle:
    """Limits wrong passwords/tokens: per client and in total, over a sliding window. In memory: a restart resets it,
    which an attacker can't trigger from outside."""

    def __init__(self, per_client=FAILURES_PER_CLIENT, total=FAILURES_TOTAL, window=FAILURE_WINDOW_SECONDS):
        self.per_client, self.total, self.window = per_client, total, window
        self.clients = {}
        self.all = deque()

    def _trim(self, q, now):
        while q and q[0] <= now - self.window:
            q.popleft()

    def blocked(self, client, now=None) -> bool:
        now = time.monotonic() if now is None else now
        self._trim(self.all, now)
        q = self.clients.get(client)
        if q is not None:
            self._trim(q, now)
            if not q:
                del self.clients[client]
                q = None
        return len(self.all) >= self.total or (q is not None and len(q) >= self.per_client)

    def fail(self, client, now=None):
        now = time.monotonic() if now is None else now
        self.all.append(now)
        self.clients.setdefault(client, deque()).append(now)


THROTTLE = FailureThrottle()


def _password_record():
    return load_password(password_path())


def _signing_key():
    secret = load_or_create_secret(credential_path())
    record = _password_record()
    return session_key(secret, record["generation"] if record else 0)


def request_is_same_origin(request) -> bool:
    """Require an explicit Origin matching this request's host and scheme."""
    origin, host = request.headers.get("origin", ""), request.headers.get("host", "")
    if not origin or not host or any(ch.isspace() for ch in host) or "@" in host:
        return False
    try:
        parsed = urlsplit(origin)
        _ = parsed.port
    except ValueError:
        return False
    return (parsed.scheme == request.url.scheme and parsed.netloc.casefold() == host.casefold()
            and parsed.path in ("", "/") and not parsed.query and not parsed.fragment
            and parsed.username is None and parsed.password is None)


def session_claims(request):
    """Return verified browser-session claims or None."""
    try:
        key = _signing_key()
    except (OSError, RuntimeError, ValueError):
        return None
    return verify_session(key, request.cookies.get(SESSION_COOKIE, ""))


def require_browser_session(request):
    """FastAPI dependency for future route protection."""
    from fastapi import HTTPException
    claims = session_claims(request)
    if claims is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return claims


def csrf_request_is_valid(request, claims) -> bool:
    """Pure check for a same-origin request carrying the session-bound CSRF token."""
    return (claims is not None and request_is_same_origin(request)
            and verify_csrf_token(claims, request.headers.get("x-csrf-token", "")))


def require_csrf(request, claims=None):
    """Validate Origin and the session-bound CSRF header for state-changing browser requests."""
    from fastapi import HTTPException
    claims = claims or session_claims(request)
    if claims is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    if not csrf_request_is_valid(request, claims):
        raise HTTPException(status_code=403, detail="CSRF validation failed")
    return claims


def _start_session(request, response, key):
    token, csrf = create_session(key, ttl_seconds=SESSION_TTL_SECONDS)
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_TTL_SECONDS, httponly=True,
                        secure=request.url.scheme == "https", samesite="strict", path="/")
    response.headers["Cache-Control"] = "no-store"
    return {"authenticated": True, "csrf_token": csrf, "expires_in": SESSION_TTL_SECONDS}


async def _json_body(request, limit=1024):
    raw = await request.body()
    if len(raw) > limit:
        raise ValueError("request too large")
    body = json.loads(raw)
    if not isinstance(body, dict):
        raise ValueError("expected an object")
    return body


def create_auth_router():
    from fastapi import APIRouter, HTTPException, Request, Response
    from fastapi.responses import JSONResponse

    router = APIRouter()

    def config_error():
        return HTTPException(status_code=503, detail="Authentication is not configured")

    @router.post("/api/auth/login")
    async def login(request: Request, response: Response):
        """Sign in with the web app password, or with the service token (scripts, older setups)."""
        if not request_is_same_origin(request):
            raise HTTPException(status_code=403, detail="Same-origin request required")
        try:
            body = await _json_body(request)
            password, token = body.get("password"), body.get("token")
            if not any(isinstance(v, str) and v for v in (password, token)):
                raise ValueError("no credential")
            if (password is not None and not isinstance(password, str)) or (token is not None and not isinstance(token, str)) \
                    or len(password or "") > 256 or len(token or "") > 128:
                raise ValueError("invalid credential")
        except (ValueError, TypeError, json.JSONDecodeError):
            raise HTTPException(status_code=400, detail="Invalid login request")
        client = client_host(request)
        if THROTTLE.blocked(client):
            raise HTTPException(status_code=429, detail="Too many wrong attempts. Wait 15 minutes and try again.")
        try:
            secret = load_or_create_secret(credential_path())
            record = _password_record()
        except (OSError, RuntimeError, ValueError):
            raise config_error()
        ok = False
        if password:
            ok = record is not None and await asyncio.to_thread(verify_password, record, password)
        elif token:
            ok = verify_bearer_token(secret, token)
        if not ok:
            THROTTLE.fail(client)
            raise HTTPException(status_code=401, detail="Wrong password" if password else "Invalid credential")
        return _start_session(request, response, session_key(secret, record["generation"] if record else 0))

    @router.post("/api/auth/setup")
    async def setup(request: Request, response: Response):
        """First visit (#62): choose the web app password. Only while none is set, only from the host computer."""
        if not request_is_same_origin(request):
            raise HTTPException(status_code=403, detail="Same-origin request required")
        if not setup_allowed_from(request):
            raise HTTPException(status_code=403, detail="Set the password from the computer the swarm runs on")
        try:
            body = await _json_body(request)
            password = body.get("password")
        except (ValueError, TypeError, json.JSONDecodeError):
            raise HTTPException(status_code=400, detail="Invalid setup request")
        problem = password_problem(password)
        if problem:
            raise HTTPException(status_code=400, detail=problem)
        try:
            secret = load_or_create_secret(credential_path())
            if _password_record() is not None:
                raise HTTPException(status_code=409, detail="A password is already set")
            # A fresh generation (the current time) ends every session from before, including any from before a
            # reset-password: a stolen cookie must not outlive the password it was issued under.
            record = await asyncio.to_thread(hash_password, password, generation=int(time.time()))
            if not store_password(password_path(), record, create_only=True):
                raise HTTPException(status_code=409, detail="A password is already set")
        except (OSError, AuthConfigurationError):
            raise config_error()
        return _start_session(request, response, session_key(secret, record["generation"]))

    @router.post("/api/auth/password")
    async def change_password(request: Request, response: Response):
        """Change the password (the middleware already required a session and CSRF). Ends every other session."""
        try:
            body = await _json_body(request)
            current, new = body.get("current"), body.get("new")
        except (ValueError, TypeError, json.JSONDecodeError):
            raise HTTPException(status_code=400, detail="Invalid request")
        problem = password_problem(new)
        if problem:
            raise HTTPException(status_code=400, detail=problem)
        client = client_host(request)
        if THROTTLE.blocked(client):
            raise HTTPException(status_code=429, detail="Too many wrong attempts. Wait 15 minutes and try again.")
        try:
            secret = load_or_create_secret(credential_path())
            record = _password_record()
        except (OSError, RuntimeError, ValueError):
            raise config_error()
        if record is None or not isinstance(current, str) or not await asyncio.to_thread(verify_password, record, current):
            THROTTLE.fail(client)
            raise HTTPException(status_code=401, detail="The current password is wrong")
        new_record = await asyncio.to_thread(hash_password, new, generation=record["generation"] + 1)
        try:
            store_password(password_path(), new_record, create_only=False)
        except OSError:
            raise config_error()
        return _start_session(request, response, session_key(secret, new_record["generation"]))

    @router.get("/api/auth/session")
    async def current_session(request: Request, response: Response):
        claims = session_claims(request)
        if claims is None:
            try:
                password_set = _password_record() is not None
            except (OSError, RuntimeError, ValueError):
                password_set = True  # fail closed: never offer setup over a broken password file
            return JSONResponse({"detail": "Authentication required", "password_set": password_set,
                                 "setup_allowed": not password_set and setup_allowed_from(request)},
                                status_code=401, headers={"Cache-Control": "no-store"})
        response.headers["Cache-Control"] = "no-store"
        return {"authenticated": True, "csrf_token": claims["csrf"], "expires_at": claims["exp"]}

    @router.post("/api/auth/logout")
    async def logout(request: Request, response: Response):
        if not request_is_same_origin(request):
            raise HTTPException(status_code=403, detail="Same-origin request required")
        response.delete_cookie(SESSION_COOKIE, path="/", httponly=True,
                               secure=request.url.scheme == "https", samesite="strict")
        response.headers["Cache-Control"] = "no-store"
        return {"authenticated": False}

    return router
