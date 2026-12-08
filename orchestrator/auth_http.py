"""Browser login/session endpoints; route protection is integrated separately and must be complete before deployment claims auth."""
import os
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from auth_core import create_session, load_or_create_secret, verify_bearer_token, verify_session, verify_csrf_token

SESSION_COOKIE = "goober_session"
SESSION_TTL_SECONDS = 3600


class LoginRequest(BaseModel):
    token: str = Field(min_length=1, max_length=128)


def credential_path():
    configured = os.environ.get("GOOBER_AUTH_FILE", "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".config" / "goober" / "auth.json"


def request_is_same_origin(request: Request) -> bool:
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


def session_claims(request: Request):
    """Return verified browser-session claims or None."""
    try:
        secret = load_or_create_secret(credential_path())
    except (OSError, RuntimeError, ValueError):
        return None
    return verify_session(secret, request.cookies.get(SESSION_COOKIE, ""))


def require_browser_session(request: Request):
    """FastAPI dependency for future route protection."""
    claims = session_claims(request)
    if claims is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return claims


def require_csrf(request: Request, claims=None):
    """Validate Origin and the session-bound CSRF header for state-changing browser requests."""
    claims = claims or session_claims(request)
    if claims is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    if not request_is_same_origin(request):
        raise HTTPException(status_code=403, detail="Same-origin request required")
    if not verify_csrf_token(claims, request.headers.get("x-csrf-token", "")):
        raise HTTPException(status_code=403, detail="CSRF validation failed")
    return claims


def create_auth_router():
    router = APIRouter()

    @router.post("/api/auth/login")
    async def login(body: LoginRequest, request: Request, response: Response):
        if not request_is_same_origin(request):
            raise HTTPException(status_code=403, detail="Same-origin request required")
        try:
            secret = load_or_create_secret(credential_path())
        except (OSError, RuntimeError, ValueError):
            raise HTTPException(status_code=503, detail="Authentication is not configured")
        if not verify_bearer_token(secret, body.token):
            raise HTTPException(status_code=401, detail="Invalid credential")
        token, csrf = create_session(secret, ttl_seconds=SESSION_TTL_SECONDS)
        response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_TTL_SECONDS, httponly=True,
                            secure=request.url.scheme == "https", samesite="strict", path="/")
        response.headers["Cache-Control"] = "no-store"
        return {"authenticated": True, "csrf_token": csrf, "expires_in": SESSION_TTL_SECONDS}

    @router.get("/api/auth/session")
    async def current_session(request: Request, response: Response):
        claims = session_claims(request)
        if claims is None:
            raise HTTPException(status_code=401, detail="Authentication required")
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
