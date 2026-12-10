"""Provider-neutral discovery adapter and registry ingestion tests."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import registry as REG
import discovery_sources as DS
from discovery_sources import OpenRouterCatalogueSource
from unittest import mock


class FakeSource:
    source_id = "fixture-catalogue"
    provider_id = "fixture"

    def fetch_models(self, fetcher=None, limit=30):
        return [{
            "source_id": self.source_id,
            "provider_id": self.provider_id,
            "upstream_id": "vendor/model:free",
            "canonical_id": "fixture/vendor/model:free",
            "display_name": "Fixture model",
            "context": 8192,
            "pricing_hint": {"prompt": "0"},
            "input_modalities_hint": ["text"],
        }][:limit]


class DiscoverySourceTests(unittest.TestCase):
    def test_openrouter_adapter_normalizes_untrusted_hints(self):
        source = OpenRouterCatalogueSource()
        payload = json.dumps({"data": [{
            "id": "vendor/model:free",
            "name": "<b>Example</b>\nmodel",
            "context_length": 8192,
            "pricing": {"prompt": "0", "completion": float("nan"), "request": True},
            "architecture": {"input_modalities": ["text", "<script>bad</script>"]},
        }]})
        rows = source.fetch_models(fetcher=lambda url: payload, limit=5)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["canonical_id"], "openrouter/vendor/model:free")
        self.assertEqual(row["display_name"], "Examplemodel")
        self.assertEqual(row["pricing_hint"], {"prompt": "0"})
        self.assertEqual(row["input_modalities_hint"], ["text", "bad"])

    def test_adapter_rejects_oversized_and_malformed_payloads(self):
        source = OpenRouterCatalogueSource()
        with self.assertRaisesRegex(ValueError, "4 MiB"):
            source.fetch_models(fetcher=lambda url: b"x" * (4 * 1024 * 1024 + 1))
        with self.assertRaisesRegex(ValueError, "invalid JSON"):
            source.fetch_models(fetcher=lambda url: b"{not-json")

    def test_registry_accepts_registered_source_and_keeps_model_unverified(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = REG.Registry(Path(tmp) / "registry.json", discovery_sources={"fixture": FakeSource()})
            found = reg.discover_models("fixture")
            self.assertEqual(found[0]["id"], "fixture/vendor/model:free")
            model = reg.models["fixture/vendor/model:free"]
            self.assertEqual(model.provider_id, "fixture")
            self.assertEqual(model.classification, REG.UNKNOWN)
            self.assertFalse(model.verified)
            self.assertEqual(model.extra["discovery_source"], "fixture-catalogue")

    def test_unknown_source_and_invalid_adapter_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = REG.Registry(Path(tmp) / "registry.json")
            with self.assertRaisesRegex(ValueError, "not registered"):
                reg.discover_models("unconfigured")
            with self.assertRaisesRegex(ValueError, "adapter contract"):
                reg.register_discovery_source("broken", object())

    def test_duplicate_source_model_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = REG.Registry(Path(tmp) / "registry.json", discovery_sources={"fixture": FakeSource()})
            first = reg.discover_models("fixture")
            second = reg.discover_models("fixture")
            self.assertEqual(len(first), 1)
            self.assertEqual(second, [])
            self.assertFalse(reg.models["fixture/vendor/model:free"].verified)



def fetch(doc):
    return lambda url: json.dumps(doc)


class OfficialCatalogueTests(unittest.TestCase):
    """#20-#25: each adapter normalizes stored sample JSON; no network, no keys."""
    OPENAI_STYLE = {"data": [{"id": "llama-3.3-70b-versatile", "context_window": 131072},
                             {"id": "vendor/model:free", "name": "<i>Free</i> one", "context_length": 8192},
                             {"id": "x-free", "context_window": True}, {"id": "bad id!"}, {"id": "../etc"},
                             "junk", {"id": "llama-3.3-70b-versatile"}]}

    def check_rows(self, rows, provider):
        for r in rows:
            self.assertEqual(r["provider_id"], provider)
            self.assertEqual(r["canonical_id"], provider + "/" + r["upstream_id"])
            self.assertNotIn("classification", r); self.assertNotIn("verified", r)
            self.assertEqual(r["pricing_hint"], {})
            self.assertIn("Unverified", r["notes"])

    def test_openai_style_adapters(self):
        for cls, provider in ((DS.GroqCatalogueSource, "groq"), (DS.KiloGatewayCatalogueSource, "kilo"),
                              (DS.OpenCodeZenCatalogueSource, "opencode-zen"), (DS.NvidiaNIMCatalogueSource, "nvidia-nim")):
            rows = cls().fetch_models(fetcher=fetch(self.OPENAI_STYLE))
            self.assertEqual([r["upstream_id"] for r in rows], ["llama-3.3-70b-versatile", "vendor/model:free", "x-free"],
                             cls.__name__)
            self.assertEqual([r["context"] for r in rows], [131072, 8192, 0])
            self.assertEqual(rows[1]["display_name"], "Free one")
            self.check_rows(rows, provider)

    def test_limit_and_payload_bounds(self):
        many = {"data": [{"id": f"m{i}"} for i in range(100)]}
        self.assertEqual(len(DS.GroqCatalogueSource().fetch_models(fetcher=fetch(many), limit=5)), 5)
        self.assertEqual(len(DS.GroqCatalogueSource().fetch_models(fetcher=fetch(many), limit=500)), 30)
        with self.assertRaisesRegex(ValueError, "4 MiB"):
            DS.KiloGatewayCatalogueSource().fetch_models(fetcher=lambda u: b"x" * (4 * 1024 * 1024 + 1))
        with self.assertRaisesRegex(ValueError, "invalid JSON"):
            DS.KiloGatewayCatalogueSource().fetch_models(fetcher=lambda u: b"{")
        with self.assertRaisesRegex(ValueError, "data list"):
            DS.KiloGatewayCatalogueSource().fetch_models(fetcher=fetch({"models": []}))

    def test_google_keeps_generate_content_models_only(self):
        doc = {"models": [
            {"name": "models/gemini-3-flash", "displayName": "Gemini 3 Flash", "inputTokenLimit": 1048576,
             "supportedGenerationMethods": ["generateContent", "countTokens"]},
            {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]},
            {"name": "gemini-no-prefix", "supportedGenerationMethods": ["generateContent"]}]}
        rows = DS.GoogleAIStudioCatalogueSource().fetch_models(fetcher=fetch(doc))
        self.assertEqual([(r["upstream_id"], r["context"]) for r in rows], [("gemini-3-flash", 1048576)])
        self.check_rows(rows, "google-ai-studio")

    def test_cloudflare_result_list_and_context_property(self):
        doc = {"result": [{"name": "@cf/meta/llama-3.3-70b-instruct-fp8-fast", "description": "Llama",
                           "properties": [{"property_id": "context_window", "value": "24000"}]},
                          {"name": "@cf/x/y", "properties": [{"property_id": "context_window", "value": "lots"}]}]}
        rows = DS.CloudflareWorkersAICatalogueSource().fetch_models(fetcher=fetch(doc))
        self.assertEqual([(r["upstream_id"], r["context"]) for r in rows],
                         [("@cf/meta/llama-3.3-70b-instruct-fp8-fast", 24000), ("@cf/x/y", 0)])
        self.check_rows(rows, "cloudflare-workers-ai")

    def test_keys_and_account_come_from_env_and_are_required(self):
        with mock.patch.dict(DS.os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "GROQ_API_KEY"):
                DS.GroqCatalogueSource().headers()
            with self.assertRaisesRegex(ValueError, "CLOUDFLARE_ACCOUNT_ID"):
                DS.CloudflareWorkersAICatalogueSource().url()
            self.assertNotIn("Authorization", DS.KiloGatewayCatalogueSource().headers())
        with mock.patch.dict(DS.os.environ, {"GEMINI_API_KEY": "k1", "GROQ_API_KEY": "k2",
                                             "CLOUDFLARE_ACCOUNT_ID": "0123456789abcdef0123456789abcdef"}, clear=True):
            self.assertEqual(DS.GoogleAIStudioCatalogueSource().headers()["x-goog-api-key"], "k1")
            self.assertEqual(DS.GroqCatalogueSource().headers()["Authorization"], "Bearer k2")
            self.assertIn("/accounts/0123456789abcdef0123456789abcdef/ai/models/search",
                          DS.CloudflareWorkersAICatalogueSource().url())
        with mock.patch.dict(DS.os.environ, {"CLOUDFLARE_ACCOUNT_ID": "../../x"}, clear=True):
            with self.assertRaises(ValueError):
                DS.CloudflareWorkersAICatalogueSource().url()

    def test_nim_notes_say_prototyping_only(self):
        self.assertIn("prototyping and development only", DS.NvidiaNIMCatalogueSource.notes)

    def test_registry_ingests_cloudflare_ids_unverified(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = DS.CloudflareWorkersAICatalogueSource()
            reg = REG.Registry(Path(tmp) / "registry.json", discovery_sources={"cf": src})
            found = reg.discover_models("cf", fetcher=fetch({"result": [{"name": "@cf/meta/llama-4-scout"}]}))
            self.assertEqual([f["id"] for f in found], ["cloudflare-workers-ai/@cf/meta/llama-4-scout"])
            m = reg.models["cloudflare-workers-ai/@cf/meta/llama-4-scout"]
            self.assertEqual((m.classification, m.verified), (REG.UNKNOWN, False))

    def test_all_sources_are_listed(self):
        self.assertEqual(len(DS.CATALOGUE_SOURCES), 6)
        for sid, s in DS.CATALOGUE_SOURCES.items():
            self.assertEqual(sid, s.source_id)
            self.assertTrue(s.endpoint.startswith("https://"))

if __name__ == "__main__":
    unittest.main()
