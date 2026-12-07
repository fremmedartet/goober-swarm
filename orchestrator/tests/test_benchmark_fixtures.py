"""Tests for versioned synthetic benchmark fixtures and adjudication validation."""
import json
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import benchmark
import benchmark_fixtures as F  # noqa: E402


def adjudication(case_id="repo-exploration", **overrides):
    row = {
        "case_id": case_id,
        "task_success": True,
        "correctness": True,
        "tests_passed": False,
        "tool_success": True,
        "evidence_codes": ["reference_match", "requirement_met"],
    }
    row.update(overrides)
    return row


class TestBenchmarkFixtures(unittest.TestCase):
    def test_fixture_catalog_matches_all_stable_benchmark_ids(self):
        catalog = F.fixtures()
        self.assertEqual(catalog["fixture_version"], F.FIXTURE_VERSION)
        self.assertEqual(
            [item["case_id"] for item in catalog["fixtures"]],
            [item["id"] for item in benchmark.BENCHMARK_CASES],
        )
        self.assertLessEqual(len(json.dumps(catalog).encode("utf-8")), F.MAX_FIXTURE_BYTES)
        for item in catalog["fixtures"]:
            self.assertTrue(item["payload"])
            self.assertTrue(item["checks"])

    def test_fixture_access_is_defensive_and_rejects_unknown_ids(self):
        first = F.get_fixture("repo-exploration")
        first["payload"]["tree"].append("injected")
        second = F.get_fixture("repo-exploration")
        self.assertNotIn("injected", second["payload"]["tree"])
        with self.assertRaises(ValueError):
            F.get_fixture("../private")

    def test_valid_adjudication_is_normalized_without_free_text(self):
        result = F.validate_adjudications([adjudication()])
        self.assertEqual(result[0]["case_id"], "repo-exploration")
        self.assertEqual(result[0]["evidence_codes"], ["reference_match", "requirement_met"])
        self.assertNotIn("response", repr(result))
        self.assertNotIn("evidence_text", repr(result))

    def test_rejects_raw_text_unknown_fields_and_missing_fields(self):
        for row in (
            adjudication(response="raw model output"),
            adjudication(evidence_text="unbounded content"),
            {key: value for key, value in adjudication().items() if key != "correctness"},
            {**adjudication(), "unknown": "value"},
        ):
            with self.subTest(row=row), self.assertRaises(ValueError):
                F.validate_adjudications([row])

    def test_rejects_unknown_duplicate_and_non_boolean_metrics(self):
        invalid = (
            [adjudication("../unknown")],
            [adjudication(), adjudication()],
            [adjudication(correctness=1)],
            [adjudication(evidence_codes=["not-a-code"])],
            [adjudication(evidence_codes=["reference_match", "reference_match"])],
            [adjudication(evidence_codes="reference_match")],
        )
        for rows in invalid:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                F.validate_adjudications(rows)

    def test_rejects_empty_or_oversized_adjudication_batches(self):
        with self.assertRaises(ValueError):
            F.validate_adjudications([])
        rows = [adjudication(case["id"]) for case in benchmark.BENCHMARK_CASES]
        self.assertEqual(len(F.validate_adjudications(rows)), 10)
        with self.assertRaises(ValueError):
            F.validate_adjudications(rows + [adjudication("repo-exploration")])


if __name__ == "__main__":
    unittest.main()
