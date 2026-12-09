"""Goober Scout: optional scheduled discovery of new free models and candidate Goobers (issue #7, section 7).

Two expansion mechanisms live side by side (7.1/7.2):
  Curated (registry.py CURATED_*)  - version-controlled, reviewed baseline (7.1).
  Discovered (Goober Scout)        - optional, DISABLED-BY-DEFAULT scheduled scans (7.2) that import
                                     catalogue entries and PROPOSE new Goober profiles for approval.

Pipeline (7.4), adapted to this codebase's seams:
  Discover      Registry.discover_openrouter() against the OFFICIAL catalogue API (7.3 source 1).
                Community lists (the issue links) informed the curated candidates; the scout itself
                only talks to official provider APIs.
  Deduplicate   The registry refuses duplicate ids; the scout additionally skips ids that are
                already curated, imported, or proposed/approved/rejected before.
  Verify        Verification stays a separate, explicit, manual reachability probe
                (Registry.probe_openrouter_free_model). The scout never sends credentials or
                prompts anywhere (7.7).
  Classify      Imports stay UNKNOWN/unverified (2.3: candidates, not promises). Only ":free"
                suffixes and zero pricing hints are recorded as hints, never as facts.
  Candidate     If the mode allows, propose a Goober profile: deterministic name, role match,
                talents and an original-artwork avatar concept, preferred runtime + fallbacks.
  Approve       suggest mode (default): a human approves via the API. auto mode remains approval-gated
                until trusted pricing/terms evidence and a passing benchmark are available (7.5).
                discovery mode: proposes nothing.
  Register      Approved OpenCode/OpenRouter candidates join the live roster at the next
                orchestrator start (agents.load_dynamic_roster). Nothing is executed or installed
                by the scout itself (7.7); no paid model is ever proposed (7.6 prefer_free).

Config lives in ~/.config/goober/discovery.json (the project's single-file JSON convention, not the
issue's conceptual TOML sketch, 7.6). Disabled by default; weekly when enabled; every invalid value
falls back to its safe default. Standard library only, like the rest of the orchestrator.
"""
import asyncio
import hashlib
import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional

import registry as REG

DISCOVERY_FILE = Path.home() / ".config" / "goober" / "discovery.json"
SCHEDULES = {"hourly": 3600.0, "daily": 86400.0, "weekly": 604800.0}
MODES = ("discovery", "suggest", "auto")
FREE_SUFFIX = ":free"

# Identity pools for generated candidates (issue 4: stable, recognisable, original artwork only).
SCOUT_NAMES = [
    "WUGGLE", "SNORLAX", "TWICK", "MOSSI", "PEBBLE", "FLUMMOX", "QUOKKA", "DIBBLE", "NOGGIN", "WISP",
    "THISTLE", "BOGGLE", "CRICKET", "DUNLIN", "EMBER", "FABLE", "GIZMO", "HAZEL", "INDIGO", "JAMBOREE",
    "KIPPER", "LUMEN", "MUNCH", "NIMBUS", "ORTOLAN", "PUCK", "QUARTZ", "RIVET", "SABLE", "TARN",
    "UMBRA", "VELVET", "WHIMSY", "XENON", "YARROW", "ZESTY", "ARLO", "BRAMBLE", "CINDER", "DILL",
]
SCOUT_AVATARS = [
    "spotted fawn wearing a magnifier pendant", "chartreuse treefrog on a circuit leaf",
    "dusk moth with keyboard-key wings", "round hedgehog carrying a tiny toolbox",
    "grey tabby kitten with a sensor whisker", "pocket owl perched on a folded blueprint",
    "amber gecko trailing stardust", "paper crane holding a soldering iron",
    "sea-glass turtle with a map shell", "copper shrew with a tuning-fork tail",
    "frosted finch with a compass feather", "moss-furred rabbit with a crystal acorn",
]

# Role matching (issue 4: a new model joins an existing role unless it adds a genuinely new speciality).
# Longest/most specific patterns first; the first match wins.
ROLE_HINTS: List[tuple] = [
    ("pixel", ("css", "ui", "web", "design", "frontend")),
    ("scribe", ("vl", "vision", "vlm", "doc", "omni")),
    ("scout", ("omni", "explore", "search", "retrieval")),
    ("atlas", ("ultra", "550b", "long", "pro", "max", "1m")),
    ("sage", ("reasoning", "thinking", "r1", "math", "logic")),
    ("forge", ("coder", "code", "codestral", "devstral", "dev", "flint")),
    ("patch", ("fix", "patch", "repair")),
    ("oracle", ("judge", "critic", "review", "eval")),
    ("spark", ("lightning", "flash", "fast", "turbo", "quick", "nano", "mini", "tiny")),
    ("relay", ("router", "gateway", "toolcall", "auto")),
]
ROLE_FALLBACK = "spark"


def _bounded_int(value, lo: int, hi: int, default: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(n, hi))


@dataclass
class DiscoveryConfig:
    """The [discovery] block of issue 7.6, adapted to the swarm's JSON config convention."""
    enabled: bool = False            # 7.6: disabled until explicitly enabled
    schedule: str = "weekly"         # hourly | daily | weekly (default weekly)
    mode: str = "suggest"            # discovery | suggest (default) | auto
    max_models_per_scan: int = 30    # [discovery.limits] (registry clamps scans to 30)
    max_candidates_per_run: int = 10
    max_runtime_seconds: int = 60    # one scan is a single bounded catalogue fetch

    def __post_init__(self):
        self.normalize()

    def normalize(self):
        if not isinstance(self.enabled, bool):
            self.enabled = bool(self.enabled) and self.enabled != 0 if isinstance(self.enabled, (int, float)) else False
        if self.schedule not in SCHEDULES:
            self.schedule = "weekly"
        if self.mode not in MODES:
            self.mode = "suggest"
        self.max_models_per_scan = _bounded_int(self.max_models_per_scan, 1, 30, 30)
        self.max_candidates_per_run = _bounded_int(self.max_candidates_per_run, 1, 30, 10)
        self.max_runtime_seconds = _bounded_int(self.max_runtime_seconds, 10, 3600, 60)

    def to_dict(self) -> dict:
        return {"enabled": self.enabled, "schedule": self.schedule, "mode": self.mode,
                "limits": {"max_models_per_scan": self.max_models_per_scan,
                           "max_candidates_per_run": self.max_candidates_per_run,
                           "max_runtime_seconds": self.max_runtime_seconds}}


def load_config(path: Path = DISCOVERY_FILE) -> "DiscoveryConfig":
    """Load the config; any missing or invalid value falls back to its safe default (never crashes)."""
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return DiscoveryConfig()
    if not isinstance(data, dict):
        return DiscoveryConfig()
    limits = data.get("limits") if isinstance(data.get("limits"), dict) else {}
    return DiscoveryConfig(
        enabled=data.get("enabled", False),
        schedule=data.get("schedule", "weekly"),
        mode=data.get("mode", "suggest"),
        max_models_per_scan=limits.get("max_models_per_scan", 30),
        max_candidates_per_run=limits.get("max_candidates_per_run", 10),
        max_runtime_seconds=limits.get("max_runtime_seconds", 60),
    )


class GooberScout:
    """Runs bounded discovery scans and manages candidate Goober profiles (issue 7.2-7.5)."""

    def __init__(self, registry: REG.Registry, path: Path = DISCOVERY_FILE,
                 clock: Callable[[], float] = time.time, fetcher=None):
        self.registry = registry
        self.path = Path(path)
        self.clock = clock
        self.fetcher = fetcher          # test seam: catalogue fetcher (url) -> bytes
        self._run_lock = threading.Lock()  # serialize scheduled/manual scans and registry writes
        self.config = load_config(self.path)
        self.state = self._load_state()
        self.report: dict = {}          # last run report (never contains secrets or prompts)

    # ---------- state (resumable: a crash mid-run cannot wedge the scheduler, 7.6) ----------
    def _load_state(self) -> dict:
        try:
            data = json.loads(self.path.read_text())
            state = data.get("state") if isinstance(data, dict) else None
            if isinstance(state, dict):
                state.pop("running", None)   # a leftover flag means the previous process died mid-run
                return state
        except (OSError, ValueError):
            pass
        return {"last_run_at": 0.0, "next_run_at": 0.0, "audit": []}

    def _save_state(self):
        """Durably replace discovery state; a crash must not leave a truncated JSON file."""
        data = self.config.to_dict()
        data["state"] = self.state
        self.path.parent.mkdir(parents=True, exist_ok=True)
        encoded = (json.dumps(data, indent=1, allow_nan=False) + "\n").encode("utf-8")
        fd, temporary = tempfile.mkstemp(prefix=".discovery-", suffix=".tmp",
                                         dir=str(self.path.parent))
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as stream:
                fd = -1
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
            dir_fd = os.open(self.path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except Exception:
            if fd >= 0:
                os.close(fd)
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise

    def _audit(self, event: str, detail: dict):
        self.state.setdefault("audit", []).append({"at": self.clock(), "event": event, "detail": detail})
        self.state["audit"] = self.state["audit"][-200:]

    # ---------- scheduling (7.6) ----------
    def interval(self) -> float:
        return SCHEDULES.get(self.config.schedule, SCHEDULES["weekly"])

    def due(self) -> bool:
        if not self.config.enabled:
            return False
        return self.clock() >= float(self.state.get("next_run_at") or 0.0)

    # ---------- config updates ----------
    def update_config(self, changes: dict) -> dict:
        """Validate and apply a partial config update; do not race an active scan."""
        if not self._run_lock.acquire(blocking=False):
            raise RuntimeError("cannot update discovery settings while a scan is running")
        try:
            return self._update_config_locked(changes)
        finally:
            self._run_lock.release()

    def _update_config_locked(self, changes: dict) -> dict:
        """Validate and apply a partial config update; invalid values are rejected, not guessed."""
        allowed = {"enabled", "schedule", "mode", "max_models_per_scan",
                   "max_candidates_per_run", "max_runtime_seconds"}
        unknown = set(changes) - allowed
        if unknown:
            raise ValueError(f"Unknown discovery settings: {', '.join(sorted(unknown))}")
        if "enabled" in changes and not isinstance(changes["enabled"], bool):
            raise ValueError("enabled must be true or false")
        if "schedule" in changes and changes["schedule"] not in SCHEDULES:
            raise ValueError("schedule must be one of: " + ", ".join(SCHEDULES))
        if "mode" in changes and changes["mode"] not in MODES:
            raise ValueError("mode must be one of: " + ", ".join(MODES))
        for key in ("max_models_per_scan", "max_candidates_per_run", "max_runtime_seconds"):
            if key in changes:
                try:
                    int(changes[key])
                except (TypeError, ValueError):
                    raise ValueError(f"{key} must be a whole number") from None
        merged = self.config.to_dict()
        limits = merged.pop("limits")
        flat = {**merged, **limits, **changes}
        self.config = DiscoveryConfig(**flat)
        if "schedule" in changes:
            self.state["next_run_at"] = self.clock() + self.interval()
        self._audit("config_update", {k: changes[k] for k in changes})
        self._save_state()
        return self.status()

    # ---------- candidate identity (issue 4: stable identity, model changes don't rebrand it) ----------
    @staticmethod
    def _hash(model_id: str) -> str:
        return hashlib.sha256(model_id.encode("utf-8")).hexdigest()

    def _candidate_id(self, model_id: str) -> str:
        return "scout-" + self._hash(model_id)[:12]

    def _pick_name(self, model_id: str, taken: set) -> str:
        digest = self._hash(model_id)
        for i in range(len(SCOUT_NAMES)):
            name = SCOUT_NAMES[(int(digest[:8], 16) + i) % len(SCOUT_NAMES)].upper()
            if name not in taken:
                return name
        return "SCOUT" + digest[:4].upper()

    @staticmethod
    def _role_for(upstream_id: str, ctx: int, hint: dict) -> str:
        text = upstream_id.lower()
        for role, keywords in ROLE_HINTS:
            if any(k in text for k in keywords):
                return role
        modalities = hint.get("input_modalities_hint") or []
        if "image" in modalities:
            return "scribe"
        if ctx >= 500_000:
            return "atlas"
        return ROLE_FALLBACK

    def _profile_for(self, row: dict, taken: set) -> dict:
        model_id = row["id"]
        upstream = model_id.split("/", 1)[1] if "/" in model_id else model_id
        ctx = row.get("context") or 0
        role = self._role_for(upstream, ctx, row)
        role_info = REG.role_of(role)
        digest = self._hash(model_id)
        avatar = SCOUT_AVATARS[int(digest[8:16], 16) % len(SCOUT_AVATARS)]
        flags = []
        if "image" in (row.get("input_modalities_hint") or []):
            flags.append("vision")
        if ctx:
            flags.append(f"{ctx // 1000}k ctx")
        talents = f"{row.get('name') or upstream}: scouted free candidate for {role_info.get('speciality', 'general work')}"
        if flags:
            talents += " (" + ", ".join(flags) + ")"
        return {
            "id": self._candidate_id(model_id),
            "model_id": model_id,
            "name": self._pick_name(model_id, taken),
            "role": role,
            "talents": talents,
            "avatar": f"Original mascot: {avatar}",
            "runtime_id": "opencode",
            "context": ctx,
            "status": "proposed",
            "experimental": False,
            "registered": False,
            "blocked": "",
            "source": "openrouter-public-models",
            "evidence": {"pricing_hint": row.get("pricing_hint") or {},
                         "input_modalities_hint": row.get("input_modalities_hint") or []},
            "created_at": self.clock(),
            "decided_at": None,
        }

    # ---------- the pipeline (7.4) ----------
    def run(self, manual: bool = False, fetcher=None) -> dict:
        """Serialize scans so scheduled/manual requests cannot race registry or audit writes."""
        if not self._run_lock.acquire(blocking=False):
            return {"skipped": "a discovery scan is already running", "ran_at": self.clock()}
        try:
            return self._run_once(manual=manual, fetcher=fetcher)
        finally:
            self._run_lock.release()

    def _run_once(self, manual: bool = False, fetcher=None) -> dict:
        """One bounded scan. Returns a metadata-only report; errors are represented in the report."""
        started = self.clock()
        if not manual and not self.config.enabled:
            self.report = {"skipped": "discovery is disabled", "ran_at": started}
            return dict(self.report)
        mode = self.config.mode
        report: dict = {"ran_at": started, "manual": bool(manual), "mode": mode}
        try:
            scan = self.registry.discover_models("openrouter",
                fetcher=fetcher if fetcher is not None else self.fetcher,
                limit=self.config.max_models_per_scan)
        except (ValueError, RuntimeError, OSError) as exc:
            # ValueError/RuntimeError messages here are fixed safe strings (no request details).
            report.update(error=str(exc) if isinstance(exc, ValueError) else "catalogue fetch failed",
                          elapsed_s=round(self.clock() - started, 2))
            self.state["last_run_at"] = started
            self.state["next_run_at"] = started + self.interval()
            self._audit("scan_error", {"manual": bool(manual)})
            self._save_state()
            self.report = report
            return report

        known: Dict[str, str] = {}
        for m in self.registry.models.values():
            if m.verified:
                known[m.id] = "curated"
        for g in self.registry.goobers.values():
            known[g["model_id"]] = g["status"]
        # final collision guard for registration time lives in agents.load_dynamic_roster; here the
        # scout only avoids re-proposing names it has already handed out.
        taken_names = {g["name"] for g in self.registry.goobers.values()}

        fresh, skipped = [], 0
        for row in scan:
            model_id = row["id"]
            if model_id in known:
                skipped += 1
                continue
            # never propose anything that is not explicitly a free catalogue entry (7.6 prefer_free)
            if not model_id.endswith(FREE_SUFFIX):
                skipped += 1
                continue
            fresh.append(row)

        proposed, auto_approved, auto_blocked = [], 0, 0
        budget = 0 if mode == "discovery" else self.config.max_candidates_per_run
        for row in fresh[:budget]:
            profile = self._profile_for(row, taken_names)
            taken_names.add(profile["name"])
            if mode == "auto":
                # Catalogue suffixes and metadata are untrusted hints, not verification.
                # Until trusted pricing/terms evidence AND a passing benchmark are wired
                # into this pipeline, auto-add must fail closed and remain approval-gated.
                profile["auto_approval_blocked"] = "verified_pricing_terms_and_benchmark_required"
                auto_blocked += 1
            self.registry.add_goober_candidate(profile)
            proposed.append({"id": profile["id"], "model_id": profile["model_id"],
                             "name": profile["name"], "role": profile["role"],
                             "status": profile["status"]})

        self.state["last_run_at"] = started
        self.state["next_run_at"] = started + self.interval()
        report.update(scanned=len(scan), fresh_free=len(fresh), skipped_existing=skipped,
                      proposed=len(proposed), auto_approved=auto_approved,
                      auto_blocked=auto_blocked,
                      candidates=proposed, elapsed_s=round(self.clock() - started, 2),
                      next_run_at=self.state["next_run_at"])
        self._audit("scan", {"manual": bool(manual), "mode": mode, "scanned": len(scan),
                             "proposed": len(proposed), "auto_approved": auto_approved,
                             "auto_blocked": auto_blocked})
        self._save_state()
        self.report = report
        return report

    # ---------- approval flow (7.4 Stage H / 7.5) ----------
    def list_candidates(self, status: str = "") -> List[dict]:
        rows = list(self.registry.goobers.values())
        if status:
            rows = [g for g in rows if g.get("status") == status]
        return rows

    def _decide(self, cid: str, status: str) -> dict:
        if not self._run_lock.acquire(blocking=False):
            raise RuntimeError("cannot decide a candidate while a discovery scan is running")
        try:
            g = self.registry.goobers.get(cid)
            if not g:
                raise KeyError(cid)
            g["status"] = status
            g["decided_at"] = self.clock()
            self._audit(status, {"candidate": cid, "model": g.get("model_id", "")})
            self.registry.save()
            self._save_state()
            return g
        finally:
            self._run_lock.release()

    def approve(self, cid: str) -> dict:
        return self._decide(cid, "approved")

    def reject(self, cid: str) -> dict:
        return self._decide(cid, "rejected")

    # ---------- reporting (7.5 DiscoveryReport) ----------
    def status(self) -> dict:
        counts: Dict[str, int] = {}
        for g in self.registry.goobers.values():
            counts[g["status"]] = counts.get(g["status"], 0) + 1
        return {"config": self.config.to_dict(),
                "schedule_interval_s": self.interval(),
                "enabled": self.config.enabled,
                "due": self.due(),
                "last_run_at": self.state.get("last_run_at", 0.0),
                "next_run_at": self.state.get("next_run_at", 0.0),
                "last_report": self.report,
                "candidate_counts": counts,
                "audit": self.state.get("audit", [])[-50:]}


async def scheduler_loop(scout: GooberScout, poll_seconds: float = 60.0, log=None):
    """The optional scheduled task (7.2/7.6): checks every minute, runs the scout when due.
    Disabled configs make this a no-op loop; nothing it does can raise into the orchestrator."""
    while True:
        try:
            if scout.due():
                await asyncio.to_thread(scout.run, False)   # urllib I/O is blocking: keep the loop responsive
                if log:
                    log.info("Goober Scout scheduled scan finished: %s candidates proposed",
                             scout.report.get("proposed", 0))
        except Exception as exc:            # never crash the swarm over discovery (7.6 resumable)
            if log:
                log.warning("Goober Scout scheduled run failed: %s", type(exc).__name__)
        await asyncio.sleep(poll_seconds)
