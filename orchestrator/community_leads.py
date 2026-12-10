"""Community free-model lists -> Goober Scout leads (#26). Leads only: never verified, never classified as free.

Community lists (the #7 discovery links) are useful pointers but not evidence: an entry says someone reported a
model as free somewhere. Each lead keeps the URL it came from, is deduplicated against the registry, and must be
checked against the provider's own docs before anything else happens. Nothing here fetches or registers anything:
callers pass the list's bytes and decide what to do with the leads.

Formats:
- Janus `lib/free-models.json`: a list of {"provider", "id", "iq"?, "ping"?}.
- Free-LLM `catalog.json`: a list (or {"models": [...]}) of objects with a provider ("provider" or "provider_id")
  and a model id ("id", "model" or "model_id"). Anything else is rejected.
"""
import json, re
from typing import Iterable, List

MAX_BYTES = 2 * 1024 * 1024
MAX_LEADS = 500
_ID = re.compile(r"@?[A-Za-z0-9][A-Za-z0-9._:/-]{0,239}")
_URL = re.compile(r"https://[A-Za-z0-9.-]+(?:/[A-Za-z0-9._~/%+-]*)?")


def provider_key(name) -> str:
    """'Google AI Studio' -> 'google-ai-studio'; '' when unusable."""
    if not isinstance(name, str): return ""
    key = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return key[:60]


def _load(payload) -> object:
    if isinstance(payload, str): payload = payload.encode("utf-8")
    if not isinstance(payload, bytes) or len(payload) > MAX_BYTES:
        raise ValueError("community list is invalid or larger than 2 MiB")
    try: return json.loads(payload)
    except (ValueError, UnicodeDecodeError): raise ValueError("community list is not valid JSON") from None


def _hint(value, hi: float):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= hi else None


def _leads(rows: Iterable, source_url: str, fmt: str) -> List[dict]:
    if not isinstance(source_url, str) or not _URL.fullmatch(source_url):
        raise ValueError("source_url must be an https URL")
    out, seen = [], set()
    for row in rows:
        if len(out) >= MAX_LEADS: break
        if not isinstance(row, dict): continue
        provider = provider_key(row.get("provider") if "provider" in row else row.get("provider_id"))
        model = next((row[k] for k in ("id", "model", "model_id") if isinstance(row.get(k), str)), "")
        if not provider or not _ID.fullmatch(model) or (provider, model) in seen: continue
        seen.add((provider, model))
        lead = {"provider": provider, "model": model, "source_url": source_url, "format": fmt,
                "verified": False, "status": "lead",
                "note": "Community report only: check the provider's own docs before any use."}
        for k, hi in (("iq", 1000), ("ping", 600_000)):
            if (v := _hint(row.get(k), hi)) is not None: lead[k + "_hint"] = v
        out.append(lead)
    return out


def parse_janus(payload, source_url: str) -> List[dict]:
    doc = _load(payload)
    if not isinstance(doc, list): raise ValueError("Janus free-models.json must be a list")
    return _leads(doc, source_url, "janus")


def parse_free_llm(payload, source_url: str) -> List[dict]:
    doc = _load(payload)
    rows = doc.get("models") if isinstance(doc, dict) else doc
    if not isinstance(rows, list): raise ValueError("Free-LLM catalog must be a list or have a models list")
    return _leads(rows, source_url, "free-llm")


def new_leads(leads: List[dict], registry) -> List[dict]:
    """Drop leads the registry already knows: same provider and model id, or the same upstream id."""
    known = set()
    for m in registry.models.values():
        upstream = (m.extra or {}).get("upstream_id") or m.id
        for mid in {m.id, upstream, m.id.split("/", 1)[-1]}:
            known.add((m.provider_id, mid))
    return [l for l in leads if (l["provider"], l["model"]) not in known]
