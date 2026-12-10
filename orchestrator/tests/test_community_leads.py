"""#26: community free-model lists become unverified, attributed, deduplicated leads. Stored samples only."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import community_leads as CL  # noqa: E402
import registry as REG        # noqa: E402

JANUS = "https://raw.githubusercontent.com/example/janus/main/lib/free-models.json"
FREE_LLM = "https://free-llm.com/catalog.json"


class CommunityLeads(unittest.TestCase):
    def test_janus_format(self):
        doc = [{"provider": "Groq", "id": "llama-3.3-70b-versatile", "iq": 71, "ping": 230},
               {"provider": "OpenRouter", "id": "vendor/model:free", "iq": "high", "ping": -1},
               {"provider": "Groq", "id": "llama-3.3-70b-versatile"},           # duplicate
               {"provider": "", "id": "x"}, {"provider": "P", "id": "bad id"}, "junk"]
        leads = CL.parse_janus(json.dumps(doc), JANUS)
        self.assertEqual([(l["provider"], l["model"]) for l in leads],
                         [("groq", "llama-3.3-70b-versatile"), ("openrouter", "vendor/model:free")])
        self.assertEqual((leads[0]["iq_hint"], leads[0]["ping_hint"]), (71, 230))
        self.assertNotIn("iq_hint", leads[1]); self.assertNotIn("ping_hint", leads[1])
        for l in leads:
            self.assertEqual((l["verified"], l["status"], l["source_url"]), (False, "lead", JANUS))
            self.assertNotIn("classification", l)
            self.assertFalse({"free", "is_free", "tier"} & set(l))

    def test_free_llm_format_list_or_models_key(self):
        rows = [{"provider_id": "Google AI Studio", "model": "gemini-3-flash"}, {"provider": "Kado", "model_id": "kado"}]
        for doc in (rows, {"models": rows}):
            leads = CL.parse_free_llm(json.dumps(doc), FREE_LLM)
            self.assertEqual([(l["provider"], l["model"]) for l in leads],
                             [("google-ai-studio", "gemini-3-flash"), ("kado", "kado")])

    def test_malformed_and_oversized_input_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "2 MiB"):
            CL.parse_janus(b"[" + b" " * CL.MAX_BYTES + b"]", JANUS)
        with self.assertRaisesRegex(ValueError, "valid JSON"):
            CL.parse_janus(b"{nope", JANUS)
        with self.assertRaisesRegex(ValueError, "must be a list"):
            CL.parse_janus(b'{"a": 1}', JANUS)
        with self.assertRaisesRegex(ValueError, "models list"):
            CL.parse_free_llm(b'{"providers": []}', FREE_LLM)
        for bad in ("http://free-llm.com/catalog.json", "javascript:alert(1)", "", None):
            with self.assertRaisesRegex(ValueError, "https"):
                CL.parse_janus(b"[]", bad)
        many = json.dumps([{"provider": "p", "id": f"m{i}"} for i in range(CL.MAX_LEADS + 50)])
        self.assertEqual(len(CL.parse_janus(many, JANUS)), CL.MAX_LEADS)

    def test_leads_known_to_the_registry_are_dropped(self):
        with tempfile.TemporaryDirectory() as td:
            reg = REG.Registry(Path(td) / "registry.json")
            known = next(iter(reg.models.values()))
            leads = CL.parse_janus(json.dumps([{"provider": known.provider_id, "id": known.id},
                                               {"provider": "brand-new", "id": "model-1"}]), JANUS)
            self.assertEqual([l["model"] for l in CL.new_leads(leads, reg)], ["model-1"])


if __name__ == "__main__":
    unittest.main()
