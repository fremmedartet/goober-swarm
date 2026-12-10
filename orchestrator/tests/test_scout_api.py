"""#15: the six Goober Scout routes in main.py, without FastAPI. The route functions are lifted from main.py's own
source and run against a real GooberScout, so the HTTP status mapping (422/404/409/502) is the shipped code."""
import ast
import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import registry as REG  # noqa: E402
import scout as SC      # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_scout import CATALOGUE  # noqa: E402

ROUTES = ("api_scout_status", "api_scout_config", "api_scout_run", "api_scout_candidates", "api_scout_approve",
          "api_scout_reject")


class HTTPException(Exception):
    def __init__(self, status_code, detail=""):
        super().__init__(detail)
        self.status_code, self.detail = status_code, detail


class Req:
    def __init__(self, **kw):
        self.kw = kw

    def model_dump(self):
        keys = ("enabled", "schedule", "mode", "max_models_per_scan", "max_candidates_per_run", "max_runtime_seconds")
        return {k: self.kw.get(k) for k in keys}


def load_routes(scout_mgr) -> dict:
    tree = ast.parse((HERE / "main.py").read_text())
    funcs = [n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name in ROUTES]
    for f in funcs:
        f.decorator_list = []
        for a in f.args.args: a.annotation = None
    ns = {"scout_mgr": scout_mgr, "HTTPException": HTTPException, "asyncio": asyncio}
    exec(compile(ast.Module(body=funcs, type_ignores=[]), "main.py", "exec"), ns)
    return {n: ns[n] for n in ROUTES}


class ScoutRoutes(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.reg = REG.Registry(self.tmp / "registry.json")
        self.scout = SC.GooberScout(self.reg, path=self.tmp / "discovery.json", clock=lambda: 1_000_000.0,
                                    fetcher=lambda url: CATALOGUE)
        self.r = load_routes(self.scout)

    def call(self, name, *a, **kw):
        return asyncio.run(self.r[name](*a, **kw))

    def status_of(self, name, *a, **kw):
        with self.assertRaises(HTTPException) as e:
            self.call(name, *a, **kw)
        return e.exception.status_code

    def test_all_six_routes_exist(self):
        self.assertEqual(sorted(self.r), sorted(ROUTES))

    def test_config_validates_with_422_and_409_while_scanning(self):
        for bad in ({"schedule": "sometimes"}, {"mode": "yolo"}, {"enabled": "yes"}, {"max_models_per_scan": "x"}):
            self.assertEqual(self.status_of("api_scout_config", Req(**bad)), 422, bad)
        out = self.call("api_scout_config", Req(schedule="daily"))
        self.assertEqual(self.scout.config.schedule, "daily")
        self.assertIsInstance(out, dict)
        self.scout._run_lock.acquire()
        try: self.assertEqual(self.status_of("api_scout_config", Req(mode="discovery")), 409)
        finally: self.scout._run_lock.release()

    def test_run_candidates_approve_reject(self):
        report = self.call("api_scout_run")
        self.assertGreaterEqual(report["proposed"], 1)
        cands = self.call("api_scout_candidates")["candidates"]
        self.assertEqual(len(cands), report["proposed"])
        cid = cands[0]["id"]
        self.assertEqual(self.call("api_scout_approve", cid)["candidate"]["status"], "approved")
        self.assertEqual([c["id"] for c in self.call("api_scout_candidates", "approved")["candidates"]], [cid])
        self.assertEqual(self.call("api_scout_reject", cid)["candidate"]["status"], "rejected")
        self.assertEqual(self.call("api_scout_candidates", "nope")["candidates"], [])

    def test_unknown_ids_are_clean_404s_and_busy_is_409(self):
        self.assertEqual(self.status_of("api_scout_approve", "no-such-id"), 404)
        self.assertEqual(self.status_of("api_scout_reject", "../../etc"), 404)
        self.call("api_scout_run")
        cid = self.call("api_scout_candidates")["candidates"][0]["id"]
        self.scout._run_lock.acquire()
        try: self.assertEqual(self.status_of("api_scout_approve", cid), 409)
        finally: self.scout._run_lock.release()

    def test_failed_scan_is_502(self):
        self.scout.fetcher = lambda url: b"{not json"
        self.assertEqual(self.status_of("api_scout_run"), 502)

    def test_status_contains_no_secrets(self):
        secret = "sk-or-v1-THIS-MUST-NOT-LEAK"
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": secret, "GROQ_API_KEY": secret}):
            self.call("api_scout_run")
            dumped = json.dumps(self.call("api_scout_status"))
        self.assertNotIn(secret, dumped)
        for word in ("api_key", "token", "password", "authorization"):
            self.assertNotIn(word, dumped.lower())
        self.assertIn("candidate_counts", dumped)


if __name__ == "__main__":
    unittest.main()
