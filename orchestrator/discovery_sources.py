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
MAX_SOURCE_ROWS = 5000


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
        for row in rows[:MAX_SOURCE_ROWS]:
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


# ---------------------------------------------------------------- more official catalogues (#20-#25)
# The same rules as the OpenRouter adapter: bounded payload, strict ids, sanitized text, nothing classified as free
# or verified. Keys come from the environment only when no test fetcher is given, and are sent only to the
# provider's own catalogue endpoint. These adapters are not wired into any scan yet.
import os  # noqa: E402

_ID = re.compile(r"@?[A-Za-z0-9][A-Za-z0-9._:/-]{0,239}")   # "@cf/..." is a Workers AI id


def _context(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 10_000_000 else 0


class _OfficialCatalogue:
    source_id = provider_id = endpoint = ""
    key_env = ""            # env var with the key; "" = keyless
    key_header = "Authorization"
    notes = "Unverified catalogue lead: pricing, free status, terms and access must be checked in the provider's docs."

    def url(self) -> str:
        return self.endpoint

    def headers(self) -> dict:
        h = {"Accept": "application/json", "User-Agent": "GooberSwarm-discovery/1.0"}
        if self.key_env:
            key = os.environ.get(self.key_env, "").strip()
            if not key: raise ValueError(f"{self.source_id} needs {self.key_env} in the Goober env file")
            h[self.key_header] = ("Bearer " + key) if self.key_header == "Authorization" else key
        return h

    def rows(self, document) -> list:
        rows = document.get("data") if isinstance(document, dict) else None
        if not isinstance(rows, list): raise ValueError("catalogue response is missing its data list")
        return rows

    def parse(self, row: dict):
        """(upstream_id, display_name, context) or None to skip the row."""
        return row.get("id"), row.get("name") or row.get("display_name") or "", \
            _context(row.get("context_window") or row.get("context_length"))

    def fetch_models(self, fetcher=None, limit: int = MAX_MODELS) -> list:
        limit = max(1, min(int(limit), MAX_MODELS))
        if fetcher is None:
            request = urllib.request.Request(self.url(), headers=self.headers())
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
        out, seen = [], set()
        for row in self.rows(document)[:MAX_SOURCE_ROWS]:
            if not isinstance(row, dict): continue
            parsed = self.parse(row)
            if not parsed: continue
            upstream_id, name, context = parsed
            if not isinstance(upstream_id, str) or not _ID.fullmatch(upstream_id) or upstream_id in seen: continue
            seen.add(upstream_id)
            out.append({"source_id": self.source_id, "provider_id": self.provider_id, "upstream_id": upstream_id,
                        "canonical_id": self.provider_id + "/" + upstream_id, "display_name": _safe_text(name, 200),
                        "context": context, "pricing_hint": {}, "input_modalities_hint": [],
                        "notes": self.notes})
            if len(out) >= limit: break
        return out


class GroqCatalogueSource(_OfficialCatalogue):
    """#20: Groq's OpenAI-style model list (needs GROQ_API_KEY)."""
    source_id, provider_id = "groq-models", "groq"
    endpoint, key_env = "https://api.groq.com/openai/v1/models", "GROQ_API_KEY"


class KiloGatewayCatalogueSource(_OfficialCatalogue):
    """#21: Kilo gateway models (keyless). An id ending in ':free' is a hint only, never a classification."""
    source_id, provider_id = "kilo-gateway-models", "kilo"
    endpoint = "https://api.kilo.ai/api/gateway/models"


class OpenCodeZenCatalogueSource(_OfficialCatalogue):
    """#22: OpenCode Zen models. An id ending in '-free' is a hint only, never a classification."""
    source_id, provider_id = "opencode-zen-models", "opencode-zen"
    endpoint = "https://opencode.ai/zen/v1/models"


class GoogleAIStudioCatalogueSource(_OfficialCatalogue):
    """#23: Gemini API models (needs GEMINI_API_KEY); only models that support generateContent."""
    source_id, provider_id = "google-ai-studio-models", "google-ai-studio"
    endpoint, key_env, key_header = "https://generativelanguage.googleapis.com/v1beta/models", "GEMINI_API_KEY", "x-goog-api-key"

    def rows(self, document) -> list:
        rows = document.get("models") if isinstance(document, dict) else None
        if not isinstance(rows, list): raise ValueError("catalogue response is missing its models list")
        return rows

    def parse(self, row: dict):
        methods = row.get("supportedGenerationMethods")
        name = row.get("name")
        if not isinstance(methods, list) or "generateContent" not in methods: return None
        if not isinstance(name, str) or not name.startswith("models/"): return None
        return name[len("models/"):], row.get("displayName") or "", _context(row.get("inputTokenLimit"))


class CloudflareWorkersAICatalogueSource(_OfficialCatalogue):
    """#24: Workers AI text-generation models (needs CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN)."""
    source_id, provider_id = "cloudflare-workers-ai-models", "cloudflare-workers-ai"
    endpoint = "https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/models/search?task=Text%20Generation"
    key_env = "CLOUDFLARE_API_TOKEN"

    def url(self) -> str:
        account = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
        if not re.fullmatch(r"[0-9a-f]{32}", account):
            raise ValueError("cloudflare-workers-ai-models needs CLOUDFLARE_ACCOUNT_ID (32 hex characters)")
        return self.endpoint.replace("{account_id}", account)

    def rows(self, document) -> list:
        rows = document.get("result") if isinstance(document, dict) else None
        if not isinstance(rows, list): raise ValueError("catalogue response is missing its result list")
        return rows

    def parse(self, row: dict):
        context = 0
        for prop in row.get("properties") or []:
            if isinstance(prop, dict) and prop.get("property_id") == "context_window":
                try: context = _context(int(str(prop.get("value"))))
                except ValueError: pass
        return row.get("name"), row.get("description") or "", context


class NvidiaNIMCatalogueSource(_OfficialCatalogue):
    """#25: NVIDIA's hosted NIM model list (keyless list; calls need NVIDIA_API_KEY)."""
    source_id, provider_id = "nvidia-nim-models", "nvidia-nim"
    endpoint = "https://integrate.api.nvidia.com/v1/models"
    notes = ("Unverified catalogue lead. NVIDIA's hosted NIM endpoints are for prototyping and development only, "
             "not production: check build.nvidia.com terms and credits before any use.")


CATALOGUE_SOURCES = {s.source_id: s for s in (GroqCatalogueSource(), KiloGatewayCatalogueSource(),
                                              OpenCodeZenCatalogueSource(), GoogleAIStudioCatalogueSource(),
                                              CloudflareWorkersAICatalogueSource(), NvidiaNIMCatalogueSource())}
