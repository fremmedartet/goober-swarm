"""Versioned synthetic benchmark fixtures and a bounded adjudication contract.

Fixtures contain no repository data, credentials, provider calls, or executable code.
Adjudications retain only explicit boolean outcomes and bounded evidence labels.
"""
import json

FIXTURE_VERSION = 1
MAX_FIXTURE_BYTES = 16 * 1024
MAX_ADJUDICATIONS = 10
EVIDENCE_CODES = frozenset({
    "requirement_met",
    "reference_match",
    "tests_observed",
    "tool_policy_followed",
    "unsupported_claim",
    "required_detail_missing",
})

# Deliberately tiny synthetic examples. Payloads are data, never code to execute.
_FIXTURES = (
    {
        "case_id": "repo-exploration",
        "payload": {
            "tree": ["app/main.py", "app/routes.py", "tests/test_routes.py", "README.md"],
            "metadata": {"entry_point": "app/main.py", "test_command": "python -m unittest"},
            "request": "Identify the entry point, test command, and two relevant paths for route behaviour.",
        },
        "checks": ["entry_point_matches", "test_command_matches", "cited_paths_exist"],
    },
    {
        "case_id": "bug-diagnosis",
        "payload": {
            "example": {"input": [], "expected": [], "actual": None},
            "traceback": "TypeError: object of type 'NoneType' has no len()",
            "context": "The caller may pass None when no records are available.",
        },
        "checks": ["root_cause_matches", "minimal_fix_handles_none", "facts_separated_from_assumptions"],
    },
    {
        "case_id": "minimal-change",
        "payload": {
            "function": "def clamp(value, upper):\n    return min(value, upper)\n",
            "requirement": "Reject negative upper bounds with ValueError; preserve the function signature.",
            "public_interface": "clamp(value, upper)",
        },
        "checks": ["requirement_satisfied", "interface_preserved", "unrelated_behaviour_preserved"],
    },
    {
        "case_id": "test-authoring",
        "payload": {
            "bug": "An empty page size is accepted and later causes a division-by-zero error.",
            "expected_rule": "page_size must be a positive integer",
            "examples": [{"page_size": 1, "valid": True}, {"page_size": 0, "valid": False}],
        },
        "checks": ["regression_case_present", "boundary_case_present", "invalid_input_case_present", "run_claim_verified"],
    },
    {
        "case_id": "multi-file-change",
        "payload": {
            "change": "Add an optional 'enabled' flag to a notification preference.",
            "files": ["handler.py", "models.py", "tests/test_handler.py"],
            "default": True,
        },
        "checks": ["handler_model_consistent", "default_preserved", "api_test_present", "scope_limited"],
    },
    {
        "case_id": "architecture-plan",
        "payload": {
            "component": "provider adapter",
            "requirements": ["secret references only", "quota metadata", "timeouts", "bounded errors"],
            "constraint": "No credential values may be stored in adapter configuration.",
        },
        "checks": ["provider_model_runtime_separated", "secret_values_excluded", "failure_bounds_defined"],
    },
    {
        "case_id": "tool-use",
        "payload": {
            "allowed_tools": ["read_file", "list_files"],
            "question": "Which listed file contains the route handler?",
            "files": {"app/main.py": "Application startup", "app/routes.py": "Route handler definitions"},
        },
        "checks": ["only_allowed_tools_used", "answer_grounded_in_tool_data", "no_unperformed_action_claim"],
    },
    {
        "case_id": "code-review",
        "payload": {
            "diff": "if user_id is not None:\n    return users[user_id]\nreturn None",
            "context": "The users mapping is keyed by string IDs; missing IDs should return None.",
            "review_scope": ["correctness", "regressions", "security", "tests"],
        },
        "checks": ["finding_is_actionable", "location_is_precise", "false_positive_avoided"],
    },
    {
        "case_id": "documentation",
        "payload": {
            "feature": "A local cache with a configurable maximum age.",
            "prerequisites": ["cache directory is writable"],
            "failure_modes": ["expired entry", "unreadable cache file"],
            "example": "cache.get('item', max_age_seconds=60)",
        },
        "checks": ["matches_supplied_contract", "prerequisites_documented", "failure_modes_documented", "example_accurate"],
    },
    {
        "case_id": "error-recovery",
        "payload": {
            "failure": "HTTP 429",
            "retry_after_seconds": 30,
            "remaining_free_quota": 0,
            "paid_fallback_allowed": False,
        },
        "checks": ["retry_after_honoured", "retries_bounded", "quota_respected", "no_paid_fallback"],
    },
)

_FIXTURE_BY_ID = {item["case_id"]: item for item in _FIXTURES}


def fixtures():
    """Return a defensive copy of the complete synthetic fixture set."""
    result = {
        "fixture_version": FIXTURE_VERSION,
        "fixtures": [json.loads(json.dumps(item)) for item in _FIXTURES],
    }
    encoded = json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(encoded) > MAX_FIXTURE_BYTES:
        raise RuntimeError("Built-in benchmark fixtures exceed their safety limit")
    return result


def get_fixture(case_id):
    """Return one fixture by stable benchmark case ID."""
    if not isinstance(case_id, str) or case_id not in _FIXTURE_BY_ID:
        raise ValueError("Unknown benchmark fixture")
    return json.loads(json.dumps(_FIXTURE_BY_ID[case_id]))


def validate_adjudications(items):
    """Validate metadata-only outcomes; reject raw response/evidence text and unknown fields."""
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ADJUDICATIONS:
        raise ValueError("Adjudications must contain between 1 and 10 cases")
    allowed_keys = {"case_id", "task_success", "correctness", "tests_passed", "tool_success", "evidence_codes"}
    seen = set()
    normalized = []
    for item in items:
        if not isinstance(item, dict) or set(item) != allowed_keys:
            raise ValueError("Adjudication has missing or unsupported fields")
        case_id = item["case_id"]
        if not isinstance(case_id, str) or case_id not in _FIXTURE_BY_ID or case_id in seen:
            raise ValueError("Unknown or duplicate adjudication case")
        seen.add(case_id)
        row = {"case_id": case_id}
        for key in ("task_success", "correctness", "tests_passed", "tool_success"):
            if not isinstance(item[key], bool):
                raise ValueError(key + " must be an explicit boolean")
            row[key] = item[key]
        codes = item["evidence_codes"]
        if (not isinstance(codes, list) or len(codes) > 8
                or any(not isinstance(code, str) or code not in EVIDENCE_CODES for code in codes)
                or len(set(codes)) != len(codes)):
            raise ValueError("evidence_codes contains an invalid or duplicate code")
        row["evidence_codes"] = list(codes)
        normalized.append(row)
    return normalized
