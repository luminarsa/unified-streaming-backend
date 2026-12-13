from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1 import platforms, platforms_administration, slider_configuration
from app.db.session import get_db


def _client(router):
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: object()
    return TestClient(app)


def test_public_platform_catalogue_does_not_require_authentication(monkeypatch):
    monkeypatch.setattr(
        platforms,
        "list_platforms",
        lambda db, active_only=False: [
            {"id": str(uuid4()), "name": "Netflix", "is_active": True}
        ],
    )
    client = _client(platforms.router)

    response = client.get("/api/v1/platforms/")

    assert response.status_code == 200
    assert response.json()[0]["name"] == "Netflix"


def test_platform_administration_still_requires_admin_authentication():
    client = _client(platforms_administration.router)

    response = client.get(f"/api/v1/platforms/{uuid4()}")

    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "ADMIN_AUTHENTICATION_REQUIRED"


def test_slider_configuration_requires_admin_authentication():
    client = _client(slider_configuration.router)

    response = client.get(
        f"/api/v1/platforms/sliders/{uuid4()}/keywords"
    )

    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "ADMIN_AUTHENTICATION_REQUIRED"
