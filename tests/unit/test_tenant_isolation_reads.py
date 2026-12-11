"""Cross-tenant read isolation (IDOR regression locks, upgrade 2026-10-07).

Live-confirmed defect: ``GET /v1/visitors/{id}`` and ``GET /v1/leads/{id}``
looked records up by id alone, so a JWT for tenant B read tenant A's visitor
profile (including email) and lead. The orchestrator's Contextualize lookups had
the same gap. These tests lock the tenant scoping on every id-based read path.
"""

from __future__ import annotations

import asyncio
import os
import sys
from datetime import UTC, datetime

sys.path.insert(0, os.path.abspath("packages/core/src"))
sys.path.insert(0, os.path.abspath("packages/event_schema/src"))
sys.path.insert(0, os.path.abspath("packages/agents/src"))
sys.path.insert(0, os.path.abspath("packages/ai_universe_adapter/src"))
sys.path.insert(0, os.path.abspath("packages/tool_runtime/src"))
sys.path.insert(0, os.path.abspath("packages/integrations/src"))
sys.path.insert(0, os.path.abspath("packages/policy_engine/src"))
sys.path.insert(0, os.path.abspath("packages/identity/src"))
sys.path.insert(0, os.path.abspath("apps/api/src"))

from cortex_api.db_models import LeadModel, ProfileModel, VisitorModel

from Cortex.tests.conftest import auth_headers

OWN_TENANT = "tenant_test"
OTHER_TENANT = "tenant_other"
VISITOR_ID = "vis_idor_lock_1"
PROFILE_ID = "prof_idor_lock_1"
LEAD_ID = "lead_idor_lock_1"


def test_cross_tenant_visitor_read_is_404(api_client, session_factory):
    _seed_with(session_factory)
    own = auth_headers(tenant_id=OWN_TENANT)
    other = auth_headers(tenant_id=OTHER_TENANT)

    # Own tenant can read its visitor (with profile).
    res = api_client.get(f"/v1/visitors/{VISITOR_ID}", headers=own)
    assert res.status_code == 200
    assert res.json()["visitor"]["profile"]["primary_email"] == "victim@example.com"

    # Another tenant must not — not even learn that the id exists.
    res = api_client.get(f"/v1/visitors/{VISITOR_ID}", headers=other)
    assert res.status_code == 404
    assert "victim@example.com" not in res.text


def test_cross_tenant_lead_read_is_404(api_client, session_factory):
    _seed_with(session_factory)
    own = auth_headers(tenant_id=OWN_TENANT)
    other = auth_headers(tenant_id=OTHER_TENANT)

    res = api_client.get(f"/v1/leads/{LEAD_ID}", headers=own)
    assert res.status_code == 200
    assert res.json()["lead"]["id"] == LEAD_ID

    res = api_client.get(f"/v1/leads/{LEAD_ID}", headers=other)
    assert res.status_code == 404
    assert "victim@example.com" not in res.text


def test_cross_tenant_lead_follow_up_is_404(api_client, session_factory):
    """A known lead id must not expose another tenant's score or recommendation."""
    from cortex_api.enhanced_crm import LeadScore, enhanced_crm

    _seed_with(session_factory)
    score = LeadScore(
        lead_id=LEAD_ID,
        tenant_id=OWN_TENANT,
        total_score=86.0,
        grade="A",
        behavior_score=30.0,
        firmographic_score=25.0,
        engagement_score=18.0,
        source_score=8.0,
        factors={},
        predicted_value=8600.0,
        churn_risk=0.1,
        segment="Enterprise Hot Lead",
    )
    previous = enhanced_crm._lead_scores.get(LEAD_ID)
    enhanced_crm._lead_scores[LEAD_ID] = score
    try:
        own = api_client.get(
            f"/api/v1/leads/{LEAD_ID}/follow-up", headers=auth_headers(tenant_id=OWN_TENANT)
        )
        assert own.status_code == 200
        assert own.json()["action"] == "schedule_demo"

        other = api_client.get(
            f"/api/v1/leads/{LEAD_ID}/follow-up", headers=auth_headers(tenant_id=OTHER_TENANT)
        )
        assert other.status_code == 404
        assert "schedule_demo" not in other.text
    finally:
        if previous is None:
            enhanced_crm._lead_scores.pop(LEAD_ID, None)
        else:
            enhanced_crm._lead_scores[LEAD_ID] = previous


def test_cross_tenant_lead_clv_is_404(api_client):
    """CLV must not disclose a score-derived forecast across tenants."""
    from cortex_api.enhanced_crm import LeadScore, enhanced_crm

    score = LeadScore(
        lead_id=LEAD_ID,
        tenant_id=OWN_TENANT,
        total_score=86.0,
        grade="A",
        behavior_score=30.0,
        firmographic_score=25.0,
        engagement_score=18.0,
        source_score=8.0,
        factors={},
        predicted_value=8600.0,
        churn_risk=0.1,
        segment="Enterprise Hot Lead",
    )
    previous = enhanced_crm._lead_scores.get(LEAD_ID)
    enhanced_crm._lead_scores[LEAD_ID] = score
    try:
        own = api_client.post(
            f"/api/v1/leads/{LEAD_ID}/clv", headers=auth_headers(tenant_id=OWN_TENANT), json={}
        )
        assert own.status_code == 200

        other = api_client.post(
            f"/api/v1/leads/{LEAD_ID}/clv", headers=auth_headers(tenant_id=OTHER_TENANT), json={}
        )
        assert other.status_code == 404
        assert "predicted_clv" not in other.text
    finally:
        if previous is None:
            enhanced_crm._lead_scores.pop(LEAD_ID, None)
        else:
            enhanced_crm._lead_scores[LEAD_ID] = previous


def test_lead_lists_are_tenant_scoped(api_client, session_factory):
    _seed_with(session_factory)

    own = api_client.get("/v1/leads", headers=auth_headers(tenant_id=OWN_TENANT)).json()
    assert {lead["id"] for lead in own["leads"]} == {LEAD_ID}

    other = api_client.get("/v1/leads", headers=auth_headers(tenant_id=OTHER_TENANT)).json()
    assert {lead["id"] for lead in other["leads"]} == {"lead_other_1"}


def test_understand_router_scoped_reads_stay_scoped(api_client, session_factory):
    """Regression lock: the understand-layer id reads were already tenant-scoped."""
    _seed_with(session_factory)
    other = auth_headers(tenant_id=OTHER_TENANT)

    res = api_client.get(f"/v1/leads/{LEAD_ID}/score", headers=other)
    assert res.status_code == 404

    res = api_client.get(f"/v1/visitors/{VISITOR_ID}/profile", headers=other)
    assert res.status_code == 404


def _seed_with(session_factory) -> None:
    """Seed through the test session factory (the DB the api_client override uses)."""

    async def _insert() -> None:
        async with session_factory() as session:
            session.add(
                VisitorModel(
                    id=VISITOR_ID,
                    tenant_id=OWN_TENANT,
                    site_id="site_test",
                    profile_id=PROFILE_ID,
                    attributes={"email": "victim@example.com"},
                    first_seen_at=datetime.now(UTC),
                    last_seen_at=datetime.now(UTC),
                )
            )
            session.add(
                ProfileModel(
                    id=PROFILE_ID,
                    tenant_id=OWN_TENANT,
                    primary_email="victim@example.com",
                    identities=[],
                    traits={},
                )
            )
            session.add(
                LeadModel(
                    id=LEAD_ID,
                    tenant_id=OWN_TENANT,
                    profile_id=PROFILE_ID,
                    score=0.9,
                    status="new",
                    source="test",
                    lead_metadata={"email": "victim@example.com"},
                )
            )
            session.add(
                LeadModel(
                    id="lead_other_1",
                    tenant_id=OTHER_TENANT,
                    profile_id="prof_other_1",
                    score=0.1,
                    status="new",
                    source="test",
                    lead_metadata={},
                )
            )
            await session.commit()

    asyncio.run(_insert())


def test_lead_creation_rejects_profile_owned_by_another_tenant(api_client, session_factory):
    async def _seed_foreign_profile():
        async with session_factory() as session:
            session.add(
                ProfileModel(
                    id="profile_owned_by_tenant_a",
                    tenant_id="tenant_a",
                    primary_email="private-a@example.com",
                    identities=[],
                    traits={},
                )
            )
            await session.commit()

    asyncio.run(_seed_foreign_profile())
    response = api_client.post(
        "/v1/leads",
        headers=auth_headers(role="cortex_operator", tenant_id="tenant_b"),
        json={"profile_id": "profile_owned_by_tenant_a", "status": "new", "metadata": {}},
    )
    assert response.status_code == 404, response.text
    assert "private-a@example.com" not in response.text


def test_lead_creation_accepts_profile_owned_by_same_tenant(api_client, session_factory):
    async def _seed_profile():
        async with session_factory() as session:
            session.add(
                ProfileModel(
                    id="profile_owned_by_tenant_c",
                    tenant_id="tenant_c",
                    primary_email="private-c@example.com",
                    identities=[],
                    traits={},
                )
            )
            await session.commit()

    asyncio.run(_seed_profile())
    response = api_client.post(
        "/v1/leads",
        headers=auth_headers(role="cortex_operator", tenant_id="tenant_c"),
        json={"profile_id": "profile_owned_by_tenant_c", "status": "new", "metadata": {}},
    )
    assert response.status_code == 200, response.text
    assert response.json()["lead"]["tenant_id"] == "tenant_c"
