from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1 import administration_accounts as accounts_api
from app.api.v1 import subscriptions as subscriptions_api
from app.api.v1.administration_dependencies import get_current_admin
from app.db.session import get_db


def _client(*routers):
    app = FastAPI()
    for router in routers:
        app.include_router(router, prefix="/api/v1")
    admin = SimpleNamespace(id=uuid4(), role="super_admin")
    app.dependency_overrides[get_current_admin] = lambda: {"admin": admin}
    app.dependency_overrides[get_db] = lambda: object()
    return TestClient(app), admin


def test_admin_can_grant_trial_to_account(monkeypatch):
    client, admin = _client(accounts_api.router)
    account_id = uuid4()
    captured = {}

    def fake_grant(**kwargs):
        captured.update(kwargs)
        return {
            "id": str(uuid4()),
            "account_id": str(account_id),
            "status": "active",
            "trial_days": kwargs["trial_days"],
            "started_at": "2026-12-20T10:00:00+02:00",
            "expires_at": "2026-12-23T10:00:00+02:00",
        }

    monkeypatch.setattr(accounts_api, "admin_create_account_trial", fake_grant)
    response = client.post(f"/api/v1/admin/accounts/{account_id}/trial", json={})

    assert response.status_code == 201
    assert response.json()["data"]["trial_days"] == 3
    assert captured["account_id"] == account_id
    assert captured["admin_id"] == admin.id


def test_admin_trial_duration_is_validated():
    client, _ = _client(accounts_api.router)
    response = client.post(
        f"/api/v1/admin/accounts/{uuid4()}/trial",
        json={"trial_days": 0},
    )
    assert response.status_code == 422


def test_admin_can_create_subscription_without_voucher(monkeypatch):
    client, admin = _client(subscriptions_api.router)
    account_id = uuid4()
    plan_id = uuid4()
    captured = {}

    def fake_assign(**kwargs):
        captured.update(kwargs)
        return {
            "id": str(uuid4()),
            "account_id": str(account_id),
            "plan_id": str(plan_id),
            "status": "pending",
            "voucher_id": kwargs["voucher_id"],
        }

    monkeypatch.setattr(subscriptions_api, "admin_assign_plan_to_account", fake_assign)
    response = client.post(
        f"/api/v1/admin/accounts/{account_id}/subscriptions",
        json={"plan_id": str(plan_id)},
    )

    assert response.status_code == 201
    assert response.json()["data"]["voucher_id"] is None
    assert captured["voucher_id"] is None
    assert captured["account_id"] == account_id
    assert captured["plan_id"] == plan_id


def test_admin_can_create_subscription_with_optional_voucher(monkeypatch):
    client, _ = _client(subscriptions_api.router)
    account_id = uuid4()
    plan_id = uuid4()
    captured = {}

    def fake_assign(**kwargs):
        captured.update(kwargs)
        return {"status": "pending", "voucher_id": kwargs["voucher_id"]}

    monkeypatch.setattr(subscriptions_api, "admin_assign_plan_to_account", fake_assign)
    response = client.post(
        f"/api/v1/admin/accounts/{account_id}/subscriptions",
        json={"plan_id": str(plan_id), "voucher_id": "VOUCHER-REF-123"},
    )

    assert response.status_code == 201
    assert captured["voucher_id"] == "VOUCHER-REF-123"


def test_admin_subscription_assignment_requires_admin_auth(monkeypatch):
    app = FastAPI()
    app.include_router(subscriptions_api.router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: object()
    response = TestClient(app).post(
        f"/api/v1/admin/accounts/{uuid4()}/subscriptions",
        json={"plan_id": str(uuid4())},
    )
    assert response.status_code == 401
