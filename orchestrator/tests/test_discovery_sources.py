"""Provider-neutral discovery adapter and registry ingestion tests."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import registry as REG
from discovery_sources import OpenRouterCatalogueSource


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


if __name__ == "__main__":
    unittest.main()
