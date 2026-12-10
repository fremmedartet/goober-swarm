"""Opt-in 'check for update' (#31): compare the running version with the latest GitHub release of this repo.

Off by default. Comparison only: nothing is downloaded or installed. A failed check is reported as "couldn't
check" and never raises. The running version comes from GOOBER_VERSION, a VERSION file next to the orchestrator,
or `git describe --tags` of the checkout, in that order.
"""
import json, os, re, subprocess, time, urllib.request
from pathlib import Path
from typing import Callable, Optional, Tuple

import selfdev

CONFIG = Path.home() / ".config" / "goober" / "update_check.json"
HERE = Path(__file__).resolve().parent
MAX_BYTES = 1024 * 1024
_VER = re.compile(r"^v?(\d{1,6})\.(\d{1,6})(?:\.(\d{1,6}))?(?:-(\d+)-g[0-9a-f]+)?(?:-dirty)?$")


def parse_version(text) -> Optional[Tuple[int, int, int, int]]:
    """'v2.8.0' -> (2, 8, 0, 0); 'v2.8.0-3-gabc123' (3 commits past the tag) -> (2, 8, 0, 3); else None."""
    m = _VER.match(text.strip()) if isinstance(text, str) else None
    if not m: return None
    return int(m[1]), int(m[2]), int(m[3] or 0), int(m[4] or 0)


def running_version(run: Callable = subprocess.run) -> str:
    v = os.environ.get("GOOBER_VERSION", "").strip()
    if v: return v[:64]
    for f in (HERE / "VERSION", HERE.parent / "VERSION"):
        try: return f.read_text(encoding="utf-8").strip()[:64]
        except OSError: pass
    try:
        p = run(["git", "describe", "--tags", "--always"], cwd=str(HERE), capture_output=True, text=True, timeout=5)
        if p.returncode == 0 and p.stdout.strip(): return p.stdout.strip()[:64]
    except (OSError, subprocess.TimeoutExpired):
        pass
    return ""


def _fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": "GooberSwarm-update-check/1.0"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return r.read(MAX_BYTES + 1)


class UpdateChecker:
    def __init__(self, path: Path = CONFIG, fetcher: Callable[[str], bytes] = _fetch,
                 version: Callable[[], str] = running_version, repo: str = selfdev.SELF_REPO):
        self.path, self.fetcher, self.version, self.repo = Path(path), fetcher, version, repo
        self.enabled = False
        try: self.enabled = json.loads(self.path.read_text(encoding="utf-8")).get("enabled") is True
        except (OSError, ValueError, AttributeError): pass
        self.last: dict = {}

    def set_enabled(self, on) -> dict:
        if not isinstance(on, bool): raise ValueError("enabled must be true or false")
        self.enabled = on
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"enabled": on}), encoding="utf-8")
        return self.status()

    def status(self) -> dict:
        return {"enabled": self.enabled, "last": self.last}

    def check(self) -> dict:
        """Never raises. status: off | update available | up to date | unknown version | couldn't check."""
        if not self.enabled:
            return {"status": "off", "detail": "Update checks are off."}
        current = self.version()
        out = {"checked_at": time.time(), "current": current, "latest": "", "url": ""}
        try:
            payload = self.fetcher(f"https://api.github.com/repos/{self.repo}/releases/latest")
            if not isinstance(payload, (bytes, str)) or len(payload) > MAX_BYTES: raise ValueError("bad response")
            doc = json.loads(payload)
            tag = doc.get("tag_name") if isinstance(doc, dict) else None
            latest = parse_version(tag)
            if not latest: raise ValueError("release has no usable version tag")
            url = doc.get("html_url") if isinstance(doc.get("html_url"), str) else ""
            out.update(latest=tag[:64], url=url if url.startswith(f"https://github.com/{self.repo}/") else "")
        except Exception as e:      # network, JSON, shape: all just "couldn't check"
            out.update(status="couldn't check", detail=f"{type(e).__name__}: {str(e)[:120]}")
            self.last = out
            return out
        mine = parse_version(current)
        if not mine:
            out.update(status="unknown version", detail=f"Running version {current or '(none)'!r} isn't a release tag.")
        elif latest[:3] > mine[:3]:
            out.update(status="update available", detail=f"{tag} is out; this is {current}.")
        else:
            out.update(status="up to date", detail=f"{current} (latest release {tag}).")
        self.last = out
        return out
