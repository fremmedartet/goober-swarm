"""Web app password login (#62): first-visit setup only from the host, password login, 30-day sessions, password change
ending old sessions, throttling. Stdlib only: a tiny stand-in for the few FastAPI names auth_http uses."""
import asyncio
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import auth_core
from auth_core import (MAX_SESSION_SECONDS, create_session, hash_password, load_password, password_problem, session_key,
                       store_password, verify_password, verify_session)


class _HTTPException(Exception):
    def __init__(self, status_code, detail=""):
        super().__init__(detail)
        self.status_code, self.detail = status_code, detail


class _Response:
    def __init__(self):
        self.headers, self.cookies, self.deleted = {}, {}, []

    def set_cookie(self, name, value, **kw):
        self.cookies[name] = (value, kw)

    def delete_cookie(self, name, **kw):
        self.deleted.append(name)


class _JSONResponse:
    def __init__(self, content, status_code=200, headers=None):
        self.content, self.status_code, self.headers = content, status_code, headers or {}


class _Router:
    def __init__(self):
        self.routes = {}

    def _add(self, method, path):
        def deco(fn):
            self.routes[(method, path)] = fn
            return fn
        return deco

    def post(self, path):
        return self._add("POST", path)

    def get(self, path):
        return self._add("GET", path)


def _fake_fastapi_modules():
    fastapi = types.ModuleType("fastapi")
    fastapi.APIRouter, fastapi.HTTPException = _Router, _HTTPException
    fastapi.Request, fastapi.Response = object, _Response
    responses = types.ModuleType("fastapi.responses")
    responses.JSONResponse = _JSONResponse
    fastapi.responses = responses
    return {"fastapi": fastapi, "fastapi.responses": responses}


import auth_http  # noqa: E402  (imports FastAPI only inside create_auth_router)


def fake_router():
    """The real route functions, registered on the stand-in router whether or not FastAPI is installed."""
    from unittest import mock
    with mock.patch.dict(sys.modules, _fake_fastapi_modules()):
        return auth_http.create_auth_router().routes


class FakeRequest:
    def __init__(self, body=None, host="10.0.2.2", headers=None, cookie=""):
        self._body = json.dumps(body or {}).encode()
        self.headers = {"origin": "http://127.0.0.1:5700", "host": "127.0.0.1:5700"}
        self.headers.update(headers or {})
        self.url = SimpleNamespace(scheme="http")
        self.client = SimpleNamespace(host=host)
        self.cookies = {auth_http.SESSION_COOKIE: cookie}

    async def body(self):
        return self._body


def run(coro):
    return asyncio.run(coro)


class TestPasswordCore(unittest.TestCase):
    def setUp(self):
        self.old_n = auth_core.SCRYPT_N
        auth_core.SCRYPT_N = 2 ** 10  # fast tests; production uses 2**17
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "goober" / "password.json"

    def tearDown(self):
        auth_core.SCRYPT_N = self.old_n
        self.tmp.cleanup()

    def test_production_cost_is_owasp_strength(self):
        self.assertGreaterEqual(self.old_n, 2 ** 17)
        self.assertEqual((auth_core.SCRYPT_R, auth_core.SCRYPT_P), (8, 1))

    def test_hash_and_verify(self):
        record = hash_password("correct horse battery")
        self.assertTrue(verify_password(record, "correct horse battery"))
        self.assertFalse(verify_password(record, "correct horse batterY"))
        self.assertFalse(verify_password(record, ""))
        self.assertNotIn("correct horse", json.dumps(record))
        self.assertNotEqual(record["salt"], hash_password("correct horse battery")["salt"])

    def test_password_rules(self):
        self.assertTrue(password_problem("short"))
        self.assertTrue(password_problem(" leading space x"))
        self.assertTrue(password_problem("x" * 257))
        self.assertTrue(password_problem(None))
        self.assertEqual(password_problem("long enough pw"), "")
        with self.assertRaises(ValueError):
            hash_password("short")

    def test_store_is_private_and_create_only_wins_once(self):
        self.assertIsNone(load_password(self.path))
        self.assertTrue(store_password(self.path, hash_password("first password!"), create_only=True))
        self.assertFalse(store_password(self.path, hash_password("second password"), create_only=True))
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertTrue(verify_password(load_password(self.path), "first password!"))
        self.assertEqual(len(list(self.path.parent.iterdir())), 1, "no temp files left behind")

    def test_unsafe_or_malformed_file_fails_closed(self):
        store_password(self.path, hash_password("first password!"), create_only=True)
        os.chmod(self.path, 0o644)
        with self.assertRaises(auth_core.AuthConfigurationError):
            load_password(self.path)
        os.chmod(self.path, 0o600)
        self.path.write_text('{"version": 1}')
        with self.assertRaises(auth_core.AuthConfigurationError):
            load_password(self.path)

    def test_malformed_record_never_verifies(self):
        record = hash_password("first password!")
        for broken in ({**record, "n": 2 ** 30}, {**record, "hash": "!!"}, {}, None):
            self.assertFalse(verify_password(broken, "first password!"))

    def test_sessions_last_thirty_days_and_no_longer(self):
        key = b"k" * 32
        token, _ = create_session(key, now=1000, ttl_seconds=MAX_SESSION_SECONDS)
        self.assertIsNotNone(verify_session(key, token, now=1000 + MAX_SESSION_SECONDS - 1))
        self.assertIsNone(verify_session(key, token, now=1000 + MAX_SESSION_SECONDS))
        with self.assertRaises(ValueError):
            create_session(key, ttl_seconds=MAX_SESSION_SECONDS + 1)

    def test_new_generation_ends_old_sessions(self):
        secret = b"s" * 32
        self.assertEqual(session_key(secret, 0), secret)
        old, _ = create_session(session_key(secret, 0))
        self.assertIsNone(verify_session(session_key(secret, 1), old))
        self.assertNotEqual(session_key(secret, 1), session_key(secret, 2))


class TestPasswordRoutes(unittest.TestCase):
    def setUp(self):
        self.old_n = auth_core.SCRYPT_N
        auth_core.SCRYPT_N = 2 ** 10
        self.tmp = tempfile.TemporaryDirectory()
        self.env = {k: os.environ.get(k) for k in ("GOOBER_AUTH_FILE", "GOOBER_PASSWORD_FILE", "GOOBER_SETUP_HOSTS")}
        os.environ["GOOBER_AUTH_FILE"] = str(Path(self.tmp.name) / "goober" / "auth.json")
        os.environ.pop("GOOBER_PASSWORD_FILE", None)
        os.environ.pop("GOOBER_SETUP_HOSTS", None)
        auth_http.THROTTLE = auth_http.FailureThrottle()
        self.routes = fake_router()

    def tearDown(self):
        auth_core.SCRYPT_N = self.old_n
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def call(self, method, path, request):
        response = _Response()
        try:
            return 200, run(self.routes[(method, path)](request, response)), response
        except _HTTPException as exc:
            return exc.status_code, exc.detail, response

    def setup_password(self, password="first password!", **kw):
        return self.call("POST", "/api/auth/setup", FakeRequest({"password": password}, **kw))

    def test_password_lives_next_to_the_service_secret(self):
        self.assertEqual(auth_http.password_path(), Path(os.environ["GOOBER_AUTH_FILE"]).with_name("password.json"))

    def test_session_reports_setup_only_to_the_host_while_unset(self):
        r = run(self.routes[("GET", "/api/auth/session")](FakeRequest(), _Response()))
        self.assertEqual((r.status_code, r.content["password_set"], r.content["setup_allowed"]), (401, False, True))
        r = run(self.routes[("GET", "/api/auth/session")](FakeRequest(host="127.0.0.1"), _Response()))
        self.assertFalse(r.content["setup_allowed"])
        self.setup_password()
        r = run(self.routes[("GET", "/api/auth/session")](FakeRequest(), _Response()))
        self.assertEqual((r.content["password_set"], r.content["setup_allowed"]), (True, False))

    def test_setup_refused_from_loopback_tailnet_proxied_or_cross_origin(self):
        for kw in ({"host": "127.0.0.1"}, {"host": "100.101.102.103"}, {"host": "10.0.2.15"},
                   {"headers": {"x-forwarded-for": "10.0.2.2"}}, {"headers": {"forwarded": "for=10.0.2.2"}},
                   {"headers": {"origin": "https://evil.example"}}):
            with self.subTest(**kw):
                status, _, _ = self.setup_password(**kw)
                self.assertEqual(status, 403)
        self.assertIsNone(load_password(auth_http.password_path()))

    def test_setup_rejects_weak_password(self):
        status, detail, _ = self.setup_password("short")
        self.assertEqual(status, 400)
        self.assertIn("at least", detail)

    def test_setup_logs_in_once_and_then_closes(self):
        status, body, response = self.setup_password()
        self.assertEqual(status, 200)
        self.assertTrue(body["authenticated"])
        value, kw = response.cookies[auth_http.SESSION_COOKIE]
        self.assertEqual((kw["max_age"], kw["httponly"], kw["samesite"]), (MAX_SESSION_SECONDS, True, "strict"))
        self.assertIsNotNone(auth_http.session_claims(FakeRequest(cookie=value)))
        status, _, _ = self.setup_password("another password")
        self.assertEqual(status, 409)
        self.assertTrue(verify_password(load_password(auth_http.password_path()), "first password!"))

    def test_sessions_from_before_a_reset_end_when_a_new_password_is_set(self):
        _, _, first = self.setup_password()
        old_cookie = first.cookies[auth_http.SESSION_COOKIE][0]
        token = auth_core.format_bearer_token(auth_core.load_or_create_secret(auth_http.credential_path()))
        _, _, by_token = self.call("POST", "/api/auth/login", FakeRequest({"token": token}))
        token_cookie = by_token.cookies[auth_http.SESSION_COOKIE][0]
        auth_http.password_path().unlink()  # what auth_cli.py reset-password does
        import time as _time
        later = _time.time() + 5
        from unittest import mock
        with mock.patch.object(auth_http.time, "time", return_value=later):
            self.assertEqual(self.setup_password("a new password")[0], 200)
        self.assertIsNone(auth_http.session_claims(FakeRequest(cookie=old_cookie)))
        self.assertIsNone(auth_http.session_claims(FakeRequest(cookie=token_cookie)))

    def test_setup_host_list_can_be_configured(self):
        os.environ["GOOBER_SETUP_HOSTS"] = "192.0.2.7"
        self.assertEqual(self.setup_password()[0], 403)
        self.assertEqual(self.setup_password(host="192.0.2.7")[0], 200)

    def test_login_with_password_from_anywhere(self):
        self.setup_password()
        status, body, response = self.call("POST", "/api/auth/login",
                                           FakeRequest({"password": "first password!"}, host="100.64.0.9"))
        self.assertEqual(status, 200)
        self.assertIn(auth_http.SESSION_COOKIE, response.cookies)
        status, detail, _ = self.call("POST", "/api/auth/login", FakeRequest({"password": "wrong password!"}))
        self.assertEqual((status, detail), (401, "Wrong password"))

    def test_token_login_still_works(self):
        secret = auth_core.load_or_create_secret(auth_http.credential_path())
        token = auth_core.format_bearer_token(secret)
        status, body, _ = self.call("POST", "/api/auth/login", FakeRequest({"token": token}))
        self.assertEqual(status, 200)

    def test_wrong_attempts_are_throttled(self):
        self.setup_password()
        for _ in range(auth_http.FAILURES_PER_CLIENT):
            self.assertEqual(self.call("POST", "/api/auth/login", FakeRequest({"password": "wrong password!"}))[0], 401)
        status, _, _ = self.call("POST", "/api/auth/login", FakeRequest({"password": "first password!"}))
        self.assertEqual(status, 429, "even the right password waits once the client is throttled")
        status, _, _ = self.call("POST", "/api/auth/login", FakeRequest({"password": "first password!"}, host="10.9.9.9"))
        self.assertEqual(status, 200, "another client is not locked out by one client's failures")

    def test_throttle_window_slides_and_has_a_global_cap(self):
        t = auth_http.FailureThrottle(per_client=2, total=3, window=10)
        t.fail("a", now=0); t.fail("a", now=1)
        self.assertTrue(t.blocked("a", now=5))
        self.assertFalse(t.blocked("a", now=11.5))
        t.fail("b", now=20); t.fail("c", now=20); t.fail("d", now=20)
        self.assertTrue(t.blocked("e", now=21))

    def test_password_change_ends_other_sessions(self):
        _, _, first = self.setup_password()
        old_cookie = first.cookies[auth_http.SESSION_COOKIE][0]
        status, detail, _ = self.call("POST", "/api/auth/password",
                                      FakeRequest({"current": "wrong password!", "new": "brand new password"}))
        self.assertEqual(status, 401)
        status, body, response = self.call("POST", "/api/auth/password",
                                           FakeRequest({"current": "first password!", "new": "brand new password"}))
        self.assertEqual(status, 200)
        self.assertIsNone(auth_http.session_claims(FakeRequest(cookie=old_cookie)))
        new_cookie = response.cookies[auth_http.SESSION_COOKIE][0]
        self.assertIsNotNone(auth_http.session_claims(FakeRequest(cookie=new_cookie)))
        self.assertEqual(self.call("POST", "/api/auth/login", FakeRequest({"password": "first password!"}))[0], 401)
        self.assertEqual(self.call("POST", "/api/auth/login", FakeRequest({"password": "brand new password"}))[0], 200)

    def test_setup_route_is_public_and_password_route_is_not(self):
        main = (Path(__file__).resolve().parents[1] / "main.py").read_text()
        public = main.split('and request.url.path not in {', 1)[1].split("}", 1)[0]
        self.assertIn('"/api/auth/setup"', public)
        self.assertNotIn('"/api/auth/password"', public)


if __name__ == "__main__":
    unittest.main()
