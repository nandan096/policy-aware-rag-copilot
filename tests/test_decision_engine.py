import pytest
from app.decision_engine import evaluate_compliance


def _clause(
    clause_id: str,
    priority: int = 10,
    scope: str = "GLOBAL",
    conditions: dict | None = None,
    decision_rule: dict | None = None,
    similarity: float = 0.85,
) -> dict:
    return {
        "sop_code": clause_id.rsplit("-", 1)[0],
        "sop_title": f"SOP for {clause_id}",
        "rule_clause_id": clause_id,
        "version_num": 1,
        "scope": scope,
        "priority": priority,
        "conditions": conditions or {},
        "decision_rule": decision_rule or {},
        "semantic_similarity": similarity,
        "kw_score": 0.25,
    }


GENERAL_NDR = _clause(
    "SOP-DEL-001-C1-V2",
    priority=10,
    scope="GLOBAL",
    conditions={"issue_type": "customer_unavailable"},
    decision_rule={
        "max_attempts": 3,
        "action_if_under_limit": "REATTEMPT_DELIVERY",
        "action_if_limit_reached": "MARK_RTO",
    },
)

VIP_OVERRIDE = _clause(
    "SOP-VIP-002-C1",
    priority=100,
    scope="OVERRIDE",
    conditions={
        "issue_type": "customer_unavailable",
        "product_type": "electronics",
        "min_value": 15000,
    },
    decision_rule={
        "max_attempts": 1,
        "action_if_under_limit": "REATTEMPT_DELIVERY",
        "action_if_limit_reached": "HOLD_AT_SECURE_CAGE_AND_RTO",
    },
)


@pytest.mark.parametrize(
    "parcel_value,attempts,expected_decision,expected_clause",
    [
        # Exact boundary 15,000 + 1 failed attempt -> VIP override triggers HOLD
        (15000, 1, "HOLD_AT_SECURE_CAGE_AND_RTO", "SOP-VIP-002-C1"),
        # 14,999 is below VIP threshold -> falls back to general rule (reattempt allowed)
        (14999, 1, "REATTEMPT_DELIVERY", "SOP-DEL-001-C1-V2"),
        # High value 45,000 + 0 failed attempts -> VIP rule matches, allows initial reattempt
        (45000, 0, "REATTEMPT_DELIVERY", "SOP-VIP-002-C1"),
        # General rule hits max_attempts=3 -> marks RTO
        (2000, 3, "MARK_RTO", "SOP-DEL-001-C1-V2"),
    ],
)
def test_vip_and_general_ndr_boundaries(parcel_value, attempts, expected_decision, expected_clause):
    res = evaluate_compliance(
        [GENERAL_NDR, VIP_OVERRIDE],
        {
            "issue_type": "customer_unavailable",
            "product_type": "electronics",
            "parcel_value": parcel_value,
            "attempts_completed": attempts,
        },
    )
    assert res["status"] == "DECIDED"
    assert res["decision_code"] == expected_decision
    assert res["winning_clause"]["rule_clause_id"] == expected_clause


def test_missing_required_field_requests_clarification():
    res = evaluate_compliance(
        [VIP_OVERRIDE],
        {
            "issue_type": "customer_unavailable",
            "product_type": "electronics",
            "parcel_value": 20000,
            # attempts_completed intentionally omitted
        },
    )
    assert res["status"] == "NEEDS_CLARIFICATION"
    assert res["decision_code"] == "CLARIFICATION_REQUIRED"
    assert res["missing_fields"] == ["attempts_completed"]


def test_equal_priority_conflict_escalates_to_needs_review():
    rule_a = _clause(
        "SOP-CONFLICT-A",
        priority=50,
        conditions={"issue_type": "damaged_parcel"},
        decision_rule={"action": "ACTION_ONE"},
    )
    rule_b = _clause(
        "SOP-CONFLICT-B",
        priority=50,
        conditions={"issue_type": "damaged_parcel"},
        decision_rule={"action": "ACTION_TWO"},
    )
    res = evaluate_compliance([rule_a, rule_b], {"issue_type": "damaged_parcel"})
    assert res["status"] == "NEEDS_REVIEW"
    assert res["decision_code"] == "CONFLICTING_EQUAL_PRIORITY_RULES"


def test_empty_conditions_clause_never_wildcard_matches():
    malformed_clause = _clause("SOP-BAD-001", conditions={}, decision_rule={"action": "AUTO_APPROVE"})
    res = evaluate_compliance([malformed_clause], {"issue_type": "customer_unavailable"})
    assert res["status"] == "ABSTAIN"


def test_low_similarity_abstains():
    weak_match = _clause("SOP-DEL-001-C1-V2", conditions={"issue_type": "customer_unavailable"}, similarity=0.45)
    res = evaluate_compliance([weak_match], {})
    assert res["status"] == "ABSTAIN"
    assert res["decision_code"] == "ABSTAIN_OUT_OF_SCOPE"