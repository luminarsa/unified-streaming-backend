from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1 import administration_accounts as accounts_api
from app.api.v1 import administration_affiliate_management as affiliate_api
from app.api.v1.administration_dependencies import get_current_admin
from app.db.session import get_db
from app.models.creator_program import CreatorMilestoneBonus
from app.services.creator_program import award_creator_milestone_bonuses


def _client(router):
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    admin = SimpleNamespace(id=uuid4(), role="super_admin")
    app.dependency_overrides[get_current_admin] = lambda: {"admin": admin}
    app.dependency_overrides[get_db] = lambda: object()
    return TestClient(app)


def test_admin_account_list_passes_search_and_pagination(monkeypatch):
    client = _client(accounts_api.router)
    captured = {}

    def fake_list(**kwargs):
        captured.update(kwargs)
        return {"total": 1, "items": [{"id": str(uuid4()), "email": "customer@example.com"}]}

    monkeypatch.setattr(accounts_api, "list_admin_accounts", fake_list)
    response = client.get(
        "/api/v1/admin/accounts",
        params={"search": "customer@example.com", "status": "active", "limit": 20, "offset": 10},
    )

    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert captured["search"] == "customer@example.com"
    assert captured["status"] == "active"
    assert captured["limit"] == 20
    assert captured["offset"] == 10


def test_admin_account_detail_returns_404_for_missing_account(monkeypatch):
    client = _client(accounts_api.router)
    monkeypatch.setattr(accounts_api, "get_admin_account_detail", lambda **kwargs: None)
    response = client.get(f"/api/v1/admin/accounts/{uuid4()}")
    assert response.status_code == 404


def test_admin_affiliate_list_passes_search_and_status(monkeypatch):
    client = _client(affiliate_api.router)
    captured = {}

    def fake_list(**kwargs):
        captured.update(kwargs)
        return {"total": 0, "items": []}

    monkeypatch.setattr(affiliate_api, "list_managed_affiliates", fake_list)
    response = client.get(
        "/api/v1/admin/affiliate-management",
        params={"search": "AFFILIATE10", "status": "approved", "limit": 25, "offset": 5},
    )

    assert response.status_code == 200
    assert response.json()["items"] == []
    assert captured["search"] == "AFFILIATE10"
    assert captured["status"] == "approved"
    assert captured["limit"] == 25
    assert captured["offset"] == 5


def test_admin_affiliate_detail_passes_separate_referral_and_subscription_pagination(monkeypatch):
    client = _client(affiliate_api.router)
    creator_id = uuid4()
    captured = {}

    def fake_detail(**kwargs):
        captured.update(kwargs)
        return {"success": True, "affiliate": {"id": str(creator_id)}}

    monkeypatch.setattr(affiliate_api, "get_managed_affiliate_detail", fake_detail)
    response = client.get(
        f"/api/v1/admin/affiliate-management/{creator_id}",
        params={
            "referrals_limit": 30,
            "referrals_offset": 10,
            "subscriptions_limit": 40,
            "subscriptions_offset": 20,
        },
    )

    assert response.status_code == 200
    assert captured["creator_id"] == creator_id
    assert captured["referrals_limit"] == 30
    assert captured["referrals_offset"] == 10
    assert captured["subscriptions_limit"] == 40
    assert captured["subscriptions_offset"] == 20


class _FakeQuery:
    def __init__(self, paid_referrals):
        self.paid_referrals = paid_referrals

    def join(self, *args, **kwargs):
        return self

    def filter(self, *args, **kwargs):
        return self

    def scalar(self):
        return self.paid_referrals

    def first(self):
        return None

    def update(self, values, synchronize_session=False):
        return 0


class _FakeDB:
    def __init__(self, paid_referrals, claimed_bonus=0):
        self.paid_referrals = paid_referrals
        self.claimed_bonus = claimed_bonus
        self.query_number = 0
        self.added = []

    def query(self, *args, **kwargs):
        self.query_number += 1
        value = self.paid_referrals if self.query_number == 1 else self.claimed_bonus
        return _FakeQuery(value)

    def add(self, value):
        self.added.append(value)

    def flush(self):
        pass


def test_paid_referral_milestones_award_only_reached_bonus_levels():
    db = _FakeDB(201)
    creator = SimpleNamespace(id=uuid4())

    awarded = award_creator_milestone_bonuses(db, creator)

    assert [item.milestone_count for item in awarded] == [200]
    assert [str(item.amount_zar) for item in awarded] == ["2500.00"]
    assert [item.status for item in awarded] == ["unclaimed"]


def test_milestone_bonus_only_pays_difference_after_previous_claims():
    db = _FakeDB(200, claimed_bonus=Decimal("500.00"))
    creator = SimpleNamespace(id=uuid4())

    awarded = award_creator_milestone_bonuses(db, creator)

    assert len(awarded) == 1
    assert awarded[0].milestone_count == 200
    assert awarded[0].amount_zar == Decimal("2000.00")
    assert awarded[0].status == "unclaimed"

def test_five_hundred_referral_milestone_pays_only_remaining_lifetime_target():
    db = _FakeDB(500, claimed_bonus=Decimal("2500.00"))
    creator = SimpleNamespace(id=uuid4())

    awarded = award_creator_milestone_bonuses(db, creator)

    assert len(awarded) == 1
    assert awarded[0].milestone_count == 500
    assert awarded[0].amount_zar == Decimal("5000.00")
    assert awarded[0].status == "unclaimed"


def test_affiliate_can_claim_milestone_bonus_once(monkeypatch):
    from app.api.v1 import creators as creator_api
    from app.api.v1.dependencies import get_current_account_id

    app = FastAPI()
    app.include_router(creator_api.router, prefix="/api/v1")
    app.dependency_overrides[get_current_account_id] = lambda: str(uuid4())
    fake_db = SimpleNamespace(commit=lambda: None, rollback=lambda: None)
    app.dependency_overrides[get_db] = lambda: fake_db
    bonus_id = uuid4()
    monkeypatch.setattr(
        creator_api,
        "claim_creator_milestone_bonus",
        lambda **kwargs: {
            "id": str(bonus_id),
            "milestone_count": 50,
            "amount_zar": "500.00",
            "currency": "ZAR",
            "status": "available",
            "claimed_at": "2026-12-11T00:00:00+00:00",
        },
    )

    response = TestClient(app).post(f"/api/v1/creators/bonuses/{bonus_id}/claim")

    assert response.status_code == 200
    assert response.json()["data"]["amount_zar"] == "500.00"
    assert response.json()["data"]["status"] == "available"
