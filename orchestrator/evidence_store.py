"""Provenance-backed provider evidence records.

Evidence is never fetched from supplied URLs. Recording a URL creates an unverified claim;
a named human reviewer must attest that the source was checked. Expiry is enforced at read time.
This store deliberately does not change model pricing classifications or approval state.
"""
import json
import ipaddress
import os
import re
import tempfile
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit


EVIDENCE_TYPES = frozenset({"pricing", "quotas", "terms", "regions", "retention"})
EVIDENCE_STATUSES = frozenset({"unverified", "verified", "rejected"})
MAX_RECORDS = 1000
DEFAULT_EVIDENCE_FILE = Path.home() / ".config" / "goober" / "provider_evidence.json"


def _clean(value, limit, field):
    if not isinstance(value, str):
        raise ValueError(f"{field} must be text")
    value = value.strip()
    if not value or len(value) > limit or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError(f"{field} is empty, too long, or contains control characters")
    return value


def _source_url(value):
    value = _clean(value, 2048, "source_url")
    parsed = urlsplit(value)
    try:
        host = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
    except ValueError:
        raise ValueError("source_url contains an invalid host or port") from None
    try:
        ipaddress.ip_address(host)
        is_ip = True
    except ValueError:
        is_ip = False
    if (parsed.scheme != "https" or not host or parsed.username or parsed.password or
            parsed.fragment or is_ip or port not in (None, 443) or
            host in {"localhost", "localhost.localdomain"} or
            host.endswith((".localhost", ".local", ".internal", ".test", ".example", ".invalid")) or
            "." not in host or not re.fullmatch(r"[a-z0-9.-]+", host)):
        raise ValueError("source_url must be a public HTTPS DNS URL without credentials or fragment")
    return value


def _digest(value):
    value = _clean(value, 64, "content_sha256").lower()
    if not re.fullmatch(r"[a-f0-9]{64}", value):
        raise ValueError("content_sha256 must be a 64-character SHA-256 hex digest")
    return value


class ProviderEvidenceStore:
    def __init__(self, path=DEFAULT_EVIDENCE_FILE, clock=time.time):
        self.path = Path(path)
        self.clock = clock
        self.records = {}
        self._load()

    def _load(self):
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            raise RuntimeError("provider evidence store is unreadable; refusing to overwrite it") from None
        if not isinstance(raw, dict) or raw.get("version") != 1 or not isinstance(raw.get("records"), list):
            raise RuntimeError("provider evidence store has an unsupported format")
        for record in raw["records"]:
            if isinstance(record, dict) and isinstance(record.get("id"), str):
                self.records[record["id"]] = record
        if len(self.records) > MAX_RECORDS:
            raise RuntimeError("provider evidence store exceeds the supported record limit")

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = (json.dumps({"version": 1, "records": list(self.records.values())},
                              indent=2, allow_nan=False) + "\n").encode("utf-8")
        fd, tmp = tempfile.mkstemp(prefix=".provider-evidence-", suffix=".tmp", dir=str(self.path.parent))
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.path)
            try:
                directory = os.open(self.path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            except OSError:
                pass
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def _view(self, record):
        item = dict(record)
        expiry = item.get("expires_at")
        item["expired"] = bool(expiry and expiry <= self.clock())
        if item["expired"]:
            item["effective_status"] = "expired"
        else:
            item["effective_status"] = item.get("status", "unverified")
        return item

    def list(self, provider_id=None, evidence_type=None):
        rows = list(self.records.values())
        if provider_id:
            rows = [r for r in rows if r["provider_id"] == provider_id]
        if evidence_type:
            rows = [r for r in rows if r["evidence_type"] == evidence_type]
        return [self._view(r) for r in sorted(rows, key=lambda x: x["created_at"], reverse=True)]

    def add(self, provider_id, evidence_type, claim, source_url, source_title,
            content_sha256, expires_at=None, model_id=None, locator=""):
        provider_id = _clean(provider_id, 80, "provider_id")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}", provider_id):
            raise ValueError("provider_id has an invalid format")
        if evidence_type not in EVIDENCE_TYPES:
            raise ValueError("unsupported evidence_type")
        claim = _clean(claim, 2000, "claim")
        source_url = _source_url(source_url)
        source_title = _clean(source_title, 240, "source_title")
        digest = _digest(content_sha256)
        if model_id is not None:
            model_id = _clean(model_id, 240, "model_id")
        if locator:
            locator = _clean(locator, 300, "locator")
        now = float(self.clock())
        if isinstance(expires_at, bool) or not isinstance(expires_at, (int, float)) or expires_at <= now:
            raise ValueError("expires_at must be a future Unix timestamp")
        if expires_at > now + 5 * 366 * 86400:
            raise ValueError("expires_at cannot be more than five years ahead")
        if len(self.records) >= MAX_RECORDS:
            raise ValueError("provider evidence store is full")
        record_id = uuid.uuid4().hex[:24]
        record = {
            "id": record_id, "provider_id": provider_id, "model_id": model_id,
            "evidence_type": evidence_type, "claim": claim, "source_url": source_url,
            "source_title": source_title, "locator": locator, "content_sha256": digest,
            "created_at": now, "expires_at": float(expires_at),
            "status": "unverified", "reviewed_at": None, "reviewer": None, "review_note": "",
        }
        self.records[record_id] = record
        try:
            self._save()
        except Exception:
            self.records.pop(record_id, None)
            raise
        return self._view(record)

    def review(self, record_id, decision, reviewer, review_note):
        record = self.records.get(record_id)
        if record is None:
            raise KeyError(record_id)
        if decision not in {"verify", "reject"}:
            raise ValueError("decision must be verify or reject")
        reviewer = _clean(reviewer, 120, "reviewer")
        review_note = _clean(review_note, 1000, "review_note")
        if decision == "verify":
            if not record.get("expires_at") or record["expires_at"] <= self.clock():
                raise ValueError("expired or non-expiring evidence cannot be verified; add a fresh record with expiry")
            if not record.get("content_sha256") or not record.get("source_url"):
                raise ValueError("evidence provenance is incomplete")
        old = dict(record)
        record.update({
            "status": "verified" if decision == "verify" else "rejected",
            "reviewed_at": float(self.clock()), "reviewer": reviewer, "review_note": review_note,
        })
        try:
            self._save()
        except Exception:
            self.records[record_id] = old
            raise
        return self._view(record)

    def _latest_by_scope(self, provider_id, evidence_type):
        # A newer record supersedes an older claim in the same scope, even when
        # the new record is rejected, unverified, or expired. Dict insertion
        # order breaks equal-clock ties in favour of the most recently added row.
        latest = {}
        for index, record in enumerate(self.records.values()):
            if record["provider_id"] != provider_id or record["evidence_type"] != evidence_type:
                continue
            scope = record.get("model_id")
            key = (float(record.get("created_at", 0)), float(record.get("reviewed_at") or 0), index)
            if scope not in latest or key > latest[scope][0]:
                latest[scope] = (key, self._view(record))
        return {scope: item[1] for scope, item in latest.items()}

    def current_verified(self, provider_id, evidence_type, model_id=None):
        latest = self._latest_by_scope(provider_id, evidence_type)
        return [
            row for scope, row in latest.items()
            if row["effective_status"] == "verified" and
            (scope is None or scope == model_id)
        ]

    def readiness(self, provider_id, model_id=None):
        """Summarize latest reviewed evidence; advisory only, never provider verification."""
        provider_id = _clean(provider_id, 80, "provider_id")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}", provider_id):
            raise ValueError("provider_id has an invalid format")
        if model_id is not None:
            model_id = _clean(model_id, 240, "model_id")
        evidence = {}
        for evidence_type in sorted(EVIDENCE_TYPES):
            latest = self._latest_by_scope(provider_id, evidence_type)
            # Exact model evidence takes precedence over provider-wide evidence.
            row = latest.get(model_id) if model_id is not None else None
            if row is None:
                row = latest.get(None)
            status = row["effective_status"] if row else "missing"
            evidence[evidence_type] = {
                "status": status,
                "evidence_id": row["id"] if row else None,
                "expires_at": row["expires_at"] if row else None,
                "reviewer": row.get("reviewer") if row else None,
            }
        missing = [kind for kind, row in evidence.items() if row["status"] != "verified"]
        return {
            "provider_id": provider_id,
            "model_id": model_id,
            "reviewed_evidence_coverage": evidence,
            "complete": not missing,
            "missing_or_unverified": missing,
            "note": "Reviewer attestations only; this does not set provider/model verified status, cost classification, routing eligibility, or Scout approval.",
        }
