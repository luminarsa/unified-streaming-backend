from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1 import administration_plans, subscriptions
from app.db.session import get_db


def _client(router):
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: object()
    return TestClient(app)


def test_admin_plan_list_requires_admin_authentication():
    client = _client(administration_plans.router)

    response = client.get("/api/v1/admin/plans")

    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "ADMIN_AUTHENTICATION_REQUIRED"


def test_admin_plan_create_requires_admin_authentication():
    client = _client(administration_plans.router)

    response = client.post("/api/v1/admin/plans", json={})

    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "ADMIN_AUTHENTICATION_REQUIRED"


def test_legacy_plan_create_route_requires_admin_authentication():
    client = _client(subscriptions.router)

    response = client.post("/api/v1/plans", json={})

    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "ADMIN_AUTHENTICATION_REQUIRED"
