"""Provider evidence provenance, review and expiry tests."""
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from evidence_store import ProviderEvidenceStore


class EvidenceStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "provider_evidence.json"
        self.now = [1_800_000_000.0]
        self.store = ProviderEvidenceStore(self.path, clock=lambda: self.now[0])
        self.digest = hashlib.sha256(b"reviewed provider policy snapshot").hexdigest()

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, **overrides):
        args = {
            "provider_id": "openrouter",
            "evidence_type": "pricing",
            "claim": "Published price is X per token",
            "source_url": "https://openrouter.ai/docs/pricing",
            "source_title": "Provider pricing documentation",
            "content_sha256": self.digest,
            "expires_at": self.now[0] + 86400,
        }
        args.update(overrides)
        return self.store.add(**args)

    def test_new_evidence_is_unverified_and_does_not_count_as_verified(self):
        row = self.add()
        self.assertEqual(row["status"], "unverified")
        self.assertEqual(row["effective_status"], "unverified")
        self.assertEqual(self.store.current_verified("openrouter", "pricing"), [])
        self.assertEqual(self.store.list("openrouter")[0]["id"], row["id"])

    def test_review_requires_reviewer_and_note_then_records_attestation(self):
        row = self.add()
        verified = self.store.review(row["id"], "verify", "operator", "Checked current provider policy page")
        self.assertEqual(verified["status"], "verified")
        self.assertEqual(verified["reviewer"], "operator")
        self.assertEqual(len(self.store.current_verified("openrouter", "pricing")), 1)
        rejected = self.store.review(row["id"], "reject", "operator", "Claim did not match the cited page")
        self.assertEqual(rejected["effective_status"], "rejected")
        self.assertEqual(self.store.current_verified("openrouter", "pricing"), [])

    def test_expired_evidence_is_not_current_and_cannot_be_verified(self):
        row = self.add()
        self.now[0] += 86401
        self.assertEqual(self.store.list()[0]["effective_status"], "expired")
        with self.assertRaisesRegex(ValueError, "expired"):
            self.store.review(row["id"], "verify", "operator", "Too old")
        with self.assertRaisesRegex(ValueError, "future Unix timestamp"):
            self.add(expires_at=self.now[0])

    def test_requires_expiry_and_rejects_non_https_or_private_style_urls(self):
        with self.assertRaisesRegex(ValueError, "expires_at"):
            self.add(expires_at=None)
        for url in (
            "http://openrouter.ai/pricing",
            "https://localhost/pricing",
            "https://127.0.0.1/pricing",
            "https://user:pass@openrouter.ai/pricing",
            "https://openrouter.ai/pricing#fragment",
            "https://openrouter.ai:444/pricing",
            "https://openrouter.ai:99999/pricing",
            "https://[::1]/pricing",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.add(source_url=url)

    def test_rejects_bad_digest_and_unknown_evidence_type(self):
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.add(content_sha256="not-a-digest")
        with self.assertRaisesRegex(ValueError, "evidence_type"):
            self.add(evidence_type="capabilities")

    def test_evidence_is_persisted_owner_only_and_reloaded(self):
        row = self.add()
        self.store.review(row["id"], "verify", "reviewer", "Inspected source and snapshot digest")
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        loaded = ProviderEvidenceStore(self.path, clock=lambda: self.now[0])
        self.assertEqual(loaded.list()[0]["status"], "verified")
        self.assertEqual(loaded.list()[0]["content_sha256"], self.digest)

    def test_corrupt_store_fails_closed_instead_of_overwriting(self):
        self.path.write_text("{broken", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "unreadable"):
            ProviderEvidenceStore(self.path, clock=lambda: self.now[0])

    def test_model_scoped_evidence_does_not_leak_to_other_models(self):
        row = self.add(model_id="openrouter/vendor/model-a")
        self.store.review(row["id"], "verify", "reviewer", "Checked exact model pricing")
        self.assertEqual(len(self.store.current_verified("openrouter", "pricing", "openrouter/vendor/model-a")), 1)
        self.assertEqual(self.store.current_verified("openrouter", "pricing", "openrouter/vendor/model-b"), [])

    def test_newer_rejected_record_supersedes_older_verified_record(self):
        first = self.add()
        self.store.review(first["id"], "verify", "reviewer", "Checked published price")
        second = self.add(claim="Corrected price claim")
        self.store.review(second["id"], "reject", "reviewer", "Source no longer supports claim")
        self.assertEqual(self.store.current_verified("openrouter", "pricing"), [])
        self.assertEqual(self.store.readiness("openrouter")["reviewed_evidence_coverage"]["pricing"]["status"], "rejected")

    def test_readiness_uses_provider_wide_and_model_specific_scope_safely(self):
        provider_price = self.add(evidence_type="pricing")
        self.store.review(provider_price["id"], "verify", "reviewer", "Reviewed provider-level pricing")
        for kind in ("quotas", "terms", "regions", "retention"):
            row = self.add(evidence_type=kind)
            self.store.review(row["id"], "verify", "reviewer", "Reviewed provider-level policy")
        ready = self.store.readiness("openrouter", "openrouter/vendor/model-a")
        self.assertTrue(ready["complete"])
        self.assertEqual(ready["missing_or_unverified"], [])
        override = self.add(evidence_type="pricing", model_id="openrouter/vendor/model-a")
        self.assertEqual(self.store.readiness("openrouter", "openrouter/vendor/model-a")["reviewed_evidence_coverage"]["pricing"]["status"], "unverified")
        self.store.review(override["id"], "verify", "reviewer", "Reviewed exact model price")
        self.assertEqual(self.store.readiness("openrouter", "openrouter/vendor/model-a")["reviewed_evidence_coverage"]["pricing"]["evidence_id"], override["id"])
        self.assertEqual(self.store.readiness("openrouter", "openrouter/vendor/model-b")["reviewed_evidence_coverage"]["pricing"]["evidence_id"], provider_price["id"])

    def test_expired_latest_record_does_not_fall_back_to_older_verified_record(self):
        first = self.add()
        self.store.review(first["id"], "verify", "reviewer", "Reviewed")
        second = self.add()
        self.now[0] += 86401
        status = self.store.readiness("openrouter")["reviewed_evidence_coverage"]["pricing"]["status"]
        self.assertEqual(status, "expired")
        self.assertEqual(self.store.current_verified("openrouter", "pricing"), [])


if __name__ == "__main__":
    unittest.main()
