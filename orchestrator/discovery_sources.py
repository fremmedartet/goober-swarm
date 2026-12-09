"""Provider-neutral catalogue discovery contracts and source adapters.

Catalogue data is untrusted metadata. Adapters normalize it for review only; they never
classify a model as free, verify terms, or authorize routing.
"""
import json
import math
import re
import urllib.request
from typing import Protocol


MAX_CATALOGUE_BYTES = 4 * 1024 * 1024
MAX_MODELS = 30


def _safe_text(value, limit):
    if not isinstance(value, str):
        return ""
    value = re.sub(r"<[^>]*>", "", value)
    return re.sub(r"[\x00-\x1f\x7f<>]", "", value).strip()[:limit]


class DiscoverySource(Protocol):
    """Contract implemented by each official provider catalogue adapter."""

    source_id: str
    provider_id: str

    def fetch_models(self, fetcher=None, limit: int = MAX_MODELS) -> list:
        """Return normalized, unverified model hints; fetcher(url) is a test seam."""
        ...


class OpenRouterCatalogueSource:
    """OpenRouter's public catalogue adapter. It makes no authenticated requests."""

    source_id = "openrouter-public-models"
    provider_id = "openrouter"
    endpoint = "https://openrouter.ai/api/v1/models"

    def fetch_models(self, fetcher=None, limit: int = MAX_MODELS) -> list:
        limit = max(1, min(int(limit), MAX_MODELS))
        if fetcher is None:
            request = urllib.request.Request(
                self.endpoint,
                headers={"Accept": "application/json", "User-Agent": "GooberSwarm-discovery/1.0"},
            )
            with urllib.request.urlopen(request, timeout=8) as response:
                payload = response.read(MAX_CATALOGUE_BYTES + 1)
        else:
            payload = fetcher(self.endpoint)
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        if not isinstance(payload, bytes) or len(payload) > MAX_CATALOGUE_BYTES:
            raise ValueError("catalogue response is invalid or exceeds 4 MiB")
        try:
            document = json.loads(payload)
        except (ValueError, UnicodeDecodeError, TypeError):
            raise ValueError("catalogue returned invalid JSON") from None
        rows = document.get("data") if isinstance(document, dict) else None
        if not isinstance(rows, list):
            raise ValueError("catalogue response is missing its data list")

        normalized = []
        for row in rows:
            if len(normalized) >= limit:
                break
            if not isinstance(row, dict):
                continue
            upstream_id = row.get("id")
            if not isinstance(upstream_id, str) or not re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,239}", upstream_id
            ):
                continue
            context = row.get("context_length")
            if not isinstance(context, int) or isinstance(context, bool) or not 1 <= context <= 10_000_000:
                context = 0
            name = _safe_text(row.get("name"), 200)
            pricing = row.get("pricing") if isinstance(row.get("pricing"), dict) else {}
            pricing_hint = {}
            for key in ("prompt", "completion", "request", "image"):
                value = pricing.get(key)
                if isinstance(value, bool) or not isinstance(value, (str, int, float)):
                    continue
                if isinstance(value, float) and not math.isfinite(value):
                    continue
                hint = _safe_text(str(value), 80)
                if hint:
                    pricing_hint[key] = hint
            architecture = row.get("architecture")
            modalities = architecture.get("input_modalities", []) if isinstance(architecture, dict) else []
            modalities_hint = [
                _safe_text(value, 40) for value in modalities[:12] if isinstance(value, str)
            ] if isinstance(modalities, list) else []
            normalized.append({
                "source_id": self.source_id,
                "provider_id": self.provider_id,
                "upstream_id": upstream_id,
                "canonical_id": self.provider_id + "/" + upstream_id,
                "display_name": name,
                "context": context,
                "pricing_hint": {k: v for k, v in pricing_hint.items() if v},
                "input_modalities_hint": [v for v in modalities_hint if v],
            })
        return normalized
