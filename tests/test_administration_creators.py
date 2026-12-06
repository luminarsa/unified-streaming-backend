from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1 import administration_creators as admin_creators_api
from app.api.v1.administration_dependencies import get_current_admin
from app.db.session import get_db


def _client():
    app = FastAPI()
    app.include_router(admin_creators_api.router, prefix="/api/v1")
    admin = SimpleNamespace(id=uuid4(), role="super_admin")
    app.dependency_overrides[get_current_admin] = lambda: {"admin": admin}
    app.dependency_overrides[get_db] = lambda: object()
    return TestClient(app), admin


def test_admin_list_affiliates(monkeypatch):
    client, _ = _client()
    affiliate = {
        "id": uuid4(),
        "account_id": uuid4(),
        "account_email": "affiliate@example.com",
        "account_phone_number": "+27820000000",
        "status": "approved",
        "approved_at": datetime.now(timezone.utc),
        "created_at": datetime.now(timezone.utc),
        "referral_codes": [
            {
                "id": uuid4(),
                "code": "AFFILIATE10",
                "is_active": True,
                "created_at": datetime.now(timezone.utc),
                "deactivated_at": None,
            }
        ],
        "payout": {
            "details_configured": True,
            "method": "payshap",
            "payout_method": "payshap",
            "account_holder_name": "Affiliate Media",
            "bank_name": None,
            "account_number": None,
            "branch_code": None,
            "payshap_phone": "+27821234567",
        },
    }
    captured = {}

    def fake_list(**kwargs):
        captured.update(kwargs)
        return {"total": 1, "items": [affiliate]}

    monkeypatch.setattr(admin_creators_api, "list_affiliates", fake_list)
    response = client.get("/api/v1/admin/affiliates")

    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["account_email"] == "affiliate@example.com"
    assert response.json()["items"][0]["referral_codes"][0]["code"] == "AFFILIATE10"
    assert response.json()["items"][0]["payout"]["payout_method"] == "payshap"
    assert response.json()["items"][0]["payout"]["payshap_phone"] == "+27821234567"
    assert captured["status"] is None


def test_admin_list_creator_applications(monkeypatch):
    client, _ = _client()
    application = {
        "id": uuid4(),
        "account_id": uuid4(),
        "account_email": "creator@example.com",
        "account_phone_number": None,
        "display_name": "Creator",
        "promotion_description": "Social promotion",
        "status": "pending",
        "created_at": datetime.now(timezone.utc),
        "reviewed_at": None,
        "review_notes": None,
        "marketing_channels": [
            {"platform": "facebook", "platform_username": "creator.page", "followers": 1200}
        ],
    }
    captured = {}

    def fake_list(**kwargs):
        captured.update(kwargs)
        return {"total": 1, "items": [application]}

    monkeypatch.setattr(admin_creators_api, "list_creator_applications", fake_list)
    response = client.get("/api/v1/admin/affiliates/applications")

    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["account_email"] == "creator@example.com"
    assert response.json()["items"][0]["marketing_channels"][0]["followers"] == 1200
    assert captured["status"] == "pending"


def test_admin_approval_endpoint_records_admin_and_returns_creator(monkeypatch):
    client, admin = _client()
    application_id = uuid4()
    creator_id = uuid4()
    captured = {}

    def fake_approve(**kwargs):
        captured.update(kwargs)
        return {
            "application_id": application_id,
            "creator_profile_id": creator_id,
            "referral_code": "ESCAPE10",
        }

    monkeypatch.setattr(admin_creators_api, "approve_admin_creator_application", fake_approve)
    response = client.post(
        f"/api/v1/admin/affiliates/applications/{application_id}/approve",
        json={"referral_code": "ESCAPE10"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "approved"
    assert response.json()["creator_profile_id"] == str(creator_id)
    assert captured["admin_account_id"] == admin.id
    assert captured["application_id"] == application_id


def test_admin_rejection_endpoint_requires_review_notes_and_records_admin(monkeypatch):
    client, admin = _client()
    application_id = uuid4()
    captured = {}

    def fake_reject(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(admin_creators_api, "reject_admin_creator_application", fake_reject)
    response = client.post(
        f"/api/v1/admin/affiliates/applications/{application_id}/reject",
        json={"review_notes": "Application does not meet programme requirements."},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    assert captured["admin_account_id"] == admin.id
    assert captured["application_id"] == application_id


def test_admin_rejects_invalid_referral_code_payload():
    client, _ = _client()
    response = client.post(
        f"/api/v1/admin/affiliates/applications/{uuid4()}/approve",
        json={"referral_code": "bad"},
    )
    assert response.status_code == 422


def test_admin_list_affiliates_pending_returns_applications_without_mixing_profiles(monkeypatch):
    client, _ = _client()
    application = {
        "id": uuid4(),
        "account_id": uuid4(),
        "account_email": "pending@example.com",
        "account_phone_number": None,
        "display_name": "Pending applicant",
        "promotion_description": "Social promotion",
        "status": "pending",
        "created_at": datetime.now(timezone.utc),
        "reviewed_at": None,
        "review_notes": None,
        "marketing_channels": [],
    }
    captured = {}

    def fake_applications(**kwargs):
        captured.update(kwargs)
        return {"total": 1, "items": [application]}

    def unexpected_affiliates(**kwargs):
        raise AssertionError("Pending requests must not query approved affiliate profiles.")

    monkeypatch.setattr(admin_creators_api, "list_creator_applications", fake_applications)
    monkeypatch.setattr(admin_creators_api, "list_affiliates", unexpected_affiliates)

    response = client.get("/api/v1/admin/affiliates?status=pending&limit=100&offset=0")

    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["status"] == "pending"
    assert response.json()["items"][0]["display_name"] == "Pending applicant"
    assert captured["status"] == "pending"
    assert captured["offset"] == 0
