from datetime import date, datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1 import administration_campaigns as campaigns_api
from app.api.v1.administration_dependencies import get_current_admin
from app.db.session import get_db


def _client():
    app = FastAPI()
    app.include_router(campaigns_api.router, prefix="/api/v1")
    admin = SimpleNamespace(id=uuid4(), role="super_admin")
    app.dependency_overrides[get_current_admin] = lambda: {"admin": admin}
    app.dependency_overrides[get_db] = lambda: object()
    return TestClient(app), admin


def test_campaign_overview_returns_service_aggregates(monkeypatch):
    client, _ = _client()
    captured = {}

    def fake_overview(db):
        captured["db"] = db
        return {
            "totals": {
                "campaigns_total": 2,
                "campaigns_active": 1,
                "registrations": 30,
                "verified_signups": 25,
                "trials_issued": 22,
                "active_trials": 4,
                "paid_conversions": 6,
                "signup_to_paid_conversion_percent": 20.0,
                "trial_to_paid_conversion_percent": 27.27,
            },
            "revenue_by_currency": {"ZAR": "599.94"},
        }

    monkeypatch.setattr(campaigns_api, "get_campaign_overview", fake_overview)
    response = client.get("/api/v1/admin/campaigns/overview")

    assert response.status_code == 200
    assert response.json()["totals"]["registrations"] == 30
    assert response.json()["totals"]["paid_conversions"] == 6
    assert response.json()["revenue_by_currency"]["ZAR"] == "599.94"


def test_campaign_list_passes_search_filters_and_pagination(monkeypatch):
    client, _ = _client()
    captured = {}

    def fake_list(db, search, status, date_from, date_to, limit, offset):
        captured.update({
            "search": search, "status": status, "date_from": date_from,
            "date_to": date_to, "limit": limit, "offset": offset,
        })
        return {"total": 1, "limit": limit, "offset": offset, "items": []}

    monkeypatch.setattr(campaigns_api, "list_campaigns", fake_list)
    response = client.get(
        "/api/v1/admin/campaigns?search=tiktok&status=active"
        "&date_from=2026-12-01&date_to=2026-12-14&limit=10&offset=20"
    )

    assert response.status_code == 200
    assert captured == {
        "search": "tiktok", "status": "active",
        "date_from": date(2026, 12, 1), "date_to": date(2026, 12, 14),
        "limit": 10, "offset": 20,
    }


def test_campaign_create_passes_admin_identity_and_validated_payload(monkeypatch):
    client, admin = _client()
    campaign_id = uuid4()
    captured = {}

    def fake_create(db, payload, admin_id):
        captured["admin_id"] = admin_id
        captured["payload"] = payload
        return {"id": str(campaign_id), "campaign_name": payload.campaign_name}

    monkeypatch.setattr(campaigns_api, "create_campaign", fake_create)
    response = client.post("/api/v1/admin/campaigns", json={
        "campaign_name": "December TikTok Launch",
        "pass_code": "TIKTOKDEC",
        "source_identifier": "campaign_tiktok_dec_2026",
        "trial_days": 3,
        "max_uses": 500,
    })

    assert response.status_code == 201
    assert response.json()["campaign"]["id"] == str(campaign_id)
    assert captured["admin_id"] == admin.id
    assert captured["payload"].trial_days == 3


def test_campaign_update_and_status_routes_forward_admin_actor(monkeypatch):
    client, admin = _client()
    campaign_id = uuid4()
    captured = {}

    def fake_update(db, selected_id, payload, admin_id):
        captured["update"] = (selected_id, payload.campaign_name, admin_id)
        return {"id": str(selected_id), "campaign_name": payload.campaign_name}

    def fake_status(db, selected_id, is_active, admin_id):
        captured["status"] = (selected_id, is_active, admin_id)
        return {"id": str(selected_id), "is_active": is_active}

    monkeypatch.setattr(campaigns_api, "update_campaign", fake_update)
    monkeypatch.setattr(campaigns_api, "set_campaign_status", fake_status)

    updated = client.patch(
        f"/api/v1/admin/campaigns/{campaign_id}",
        json={"campaign_name": "Updated campaign"},
    )
    paused = client.patch(
        f"/api/v1/admin/campaigns/{campaign_id}/status",
        json={"is_active": False},
    )

    assert updated.status_code == 200
    assert paused.status_code == 200
    assert captured["update"] == (campaign_id, "Updated campaign", admin.id)
    assert captured["status"] == (campaign_id, False, admin.id)


def test_campaign_registrations_and_performance_routes(monkeypatch):
    client, _ = _client()
    campaign_id = uuid4()
    captured = {}

    def fake_registrations(db, selected_id, date_from, date_to, limit, offset):
        captured["registrations"] = (selected_id, date_from, date_to, limit, offset)
        return {"campaign_id": str(selected_id), "total": 0, "items": []}

    def fake_performance(db, selected_id, date_from, date_to):
        captured["performance"] = (selected_id, date_from, date_to)
        return {"campaign_id": str(selected_id), "daily": []}

    monkeypatch.setattr(campaigns_api, "list_campaign_registrations", fake_registrations)
    monkeypatch.setattr(campaigns_api, "get_campaign_performance", fake_performance)

    registrations = client.get(
        f"/api/v1/admin/campaigns/{campaign_id}/registrations?limit=25&offset=5"
    )
    performance = client.get(
        f"/api/v1/admin/campaigns/{campaign_id}/performance"
        "?date_from=2026-12-01&date_to=2026-12-14"
    )

    assert registrations.status_code == 200
    assert performance.status_code == 200
    assert captured["registrations"] == (campaign_id, None, None, 25, 5)
    assert captured["performance"] == (
        campaign_id, date(2026, 12, 1), date(2026, 12, 14)
    )
