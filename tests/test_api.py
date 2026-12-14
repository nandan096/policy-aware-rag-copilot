from fastapi.testclient import TestClient
from app import copilot, main

client = TestClient(main.app)


def test_evaluate_endpoint_falls_back_when_llm_fails(monkeypatch):
    # 1. Mock retrieval to return a deterministic clause in memory (no Neon DB call)
    monkeypatch.setattr(
        copilot,
        "retrieve_applicable_clauses",
        lambda query_text, incident_date, top_k=5: [
            {
                "sop_code": "SOP-ADR-006",
                "sop_title": "Wrong Address SOP",
                "rule_clause_id": "SOP-ADR-006-C1",
                "version_num": 1,
                "scope": "GLOBAL",
                "priority": 10,
                "valid_from": "2026-01-01",
                "valid_to": None,
                "conditions": {"issue_type": "address_change"},
                "decision_rule": {
                    "max_distance_km": 2.0,
                    "required_fields": ["distance_km"],
                    "action_if_within_limit": "DELIVER_WITH_GPS_CAPTURE",
                    "action_if_beyond_limit": "MARK_ADDRESS_MISROUTE_HUB_TRANSFER",
                },
                "content": "Deliver with GPS capture if within 2 km.",
                "semantic_similarity": 0.90,
                "kw_score": 0.40,
            }
        ],
    )

    # 2. Simulate Gemini/Groq outage during explanation generation
    def _broken_llm(*args, **kwargs):
        raise RuntimeError("Simulated LLM provider outage")

    monkeypatch.setattr(copilot, "_generate_grounded_explanation", _broken_llm)

    # 3. Call POST /api/evaluate -> should NOT return 500; must fall back cleanly
    resp = client.post(
        "/api/evaluate",
        json={
            "incident_date": "2026-08-10",
            "issue_type": "address_change",
            "distance_km": 1.5,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "DECIDED"
    assert body["decision_code"] == "DELIVER_WITH_GPS_CAPTURE"
    assert body["cited_clause_ids"] == ["SOP-ADR-006-C1"]
    assert "Deliver with GPS capture" in body["explanation"]


def test_evaluate_rejects_negative_parcel_value():
    resp = client.post(
        "/api/evaluate",
        json={
            "incident_date": "2026-08-10",
            "parcel_value": -500,
        },
    )
    assert resp.status_code == 422


def test_tickets_endpoint_enforces_limit_bounds_and_rate_limit(monkeypatch):
    # Out-of-bounds limit (> 50) rejected by FastAPI validation
    bad_resp = client.get("/api/tickets?limit=999")
    assert bad_resp.status_code == 422

    # Mock DB cursor for /api/tickets
    class DummyCursor:
        def execute(self, *args, **kwargs):
            pass

        def fetchall(self):
            return []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    monkeypatch.setattr(main, "get_db_cursor", lambda: DummyCursor())
    main._rate_buckets.clear()

    # 60 requests succeed, 61st hits 429 rate limit
    for _ in range(60):
        assert client.get("/api/tickets").status_code == 200
    assert client.get("/api/tickets").status_code == 429