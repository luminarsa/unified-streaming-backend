from datetime import date
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1 import administration_onevoucher as admin_onevoucher_api
from app.api.v1.administration_dependencies import get_current_admin
from app.db.session import get_db


def _client():
    app = FastAPI()
    app.include_router(admin_onevoucher_api.router, prefix="/api/v1")
    admin = SimpleNamespace(id=uuid4(), role="super_admin")
    app.dependency_overrides[get_current_admin] = lambda: {"admin": admin}
    app.dependency_overrides[get_db] = lambda: object()
    return TestClient(app)


def test_admin_onevoucher_history_passes_search_filters_and_pagination(monkeypatch):
    client = _client()
    captured = {}

    def fake_history(db, auth_context, search, status, start_date, end_date, page, limit):
        captured.update({
            "search": search,
            "status": status,
            "start_date": start_date,
            "end_date": end_date,
            "page": page,
            "limit": limit,
        })
        return {
            "success": True,
            "items": [{"entry_uuid": str(uuid4()), "history_status": "reversed"}],
            "pagination": {"page": page, "limit": limit, "total": 1},
        }

    monkeypatch.setattr(
        admin_onevoucher_api, "search_onevoucher_admin_history", fake_history
    )
    response = client.get(
        "/api/v1/admin/onevoucher/history",
        params={
            "search": "customer@example.com",
            "status": "reversed",
            "start_date": "2026-12-01",
            "end_date": "2026-12-10",
            "page": 2,
            "limit": 10,
        },
    )

    assert response.status_code == 200
    assert response.json()["items"][0]["history_status"] == "reversed"
    assert captured == {
        "search": "customer@example.com",
        "status": "reversed",
        "start_date": date(2026, 12, 1),
        "end_date": date(2026, 12, 10),
        "page": 2,
        "limit": 10,
    }


def test_admin_onevoucher_history_uses_safe_defaults(monkeypatch):
    client = _client()
    captured = {}

    def fake_history(db, auth_context, search, status, start_date, end_date, page, limit):
        captured.update({"status": status, "page": page, "limit": limit})
        return {"success": True, "items": [], "pagination": {}}

    monkeypatch.setattr(
        admin_onevoucher_api, "search_onevoucher_admin_history", fake_history
    )
    response = client.get("/api/v1/admin/onevoucher/history")

    assert response.status_code == 200
    assert captured == {"status": "all", "page": 1, "limit": 25}


def test_admin_onevoucher_history_rejects_invalid_pagination():
    client = _client()
    response = client.get("/api/v1/admin/onevoucher/history?limit=500")
    assert response.status_code == 422
