from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

from app.services.content import _get_home_access_status


class _ScalarsResult:
    def __init__(self, values):
        self.values = values

    def all(self):
        return self.values


class _FakeDB:
    def __init__(self, subscriptions, trial_results, plan=None):
        self.subscriptions = subscriptions
        self.trial_results = iter(trial_results)
        self.plan = plan

    def scalars(self, _statement):
        return _ScalarsResult(self.subscriptions)

    def scalar(self, _statement):
        return next(self.trial_results)

    def get(self, _model, _identity):
        return self.plan


def _expired_subscription(now):
    plan_id = uuid4()
    plan = SimpleNamespace(
        id=plan_id,
        code="PLUS",
        name="Lumina Plus",
        currency="ZAR",
        price_minor=140000,
        billing_interval="Monthly",
    )
    subscription = SimpleNamespace(
        id=uuid4(),
        plan_id=plan_id,
        status="expired",
        provider="onevoucher",
        current_period_start=now - timedelta(days=30),
        current_period_end=now - timedelta(days=1),
        cancel_at_period_end=False,
        created_at=now - timedelta(days=30),
    )
    return subscription, plan


def test_home_access_status_returns_expired_subscription_and_message():
    now = datetime.now(timezone.utc)
    subscription, plan = _expired_subscription(now)
    db = _FakeDB([subscription], [None, None], plan)

    result = _get_home_access_status(db, uuid4())

    assert result["access_status"] == "subscription_expired"
    assert result["message"] == "Your subscription has expired."
    assert result["has_access"] is False
    assert result["current_subscription"]["id"] == str(subscription.id)
    assert result["current_subscription"]["status"] == "expired"
    assert result["current_subscription"]["plan"]["name"] == "Lumina Plus"


def test_home_access_status_reports_expired_free_trial():
    now = datetime.now(timezone.utc)
    trial = SimpleNamespace(
        id=uuid4(),
        status="expired",
        trial_days=3,
        started_at=now - timedelta(days=5),
        expires_at=now - timedelta(days=2),
    )
    db = _FakeDB([], [None, trial])

    result = _get_home_access_status(db, uuid4())

    assert result["access_status"] == "trial_expired"
    assert result["message"] == "Your free trial has expired."
    assert result["has_active_trial"] is False
    assert result["trial"]["status"] == "expired"
    assert result["trial"]["trial_days"] == 3


def test_home_access_status_prefers_active_trial_over_expired_subscription():
    now = datetime.now(timezone.utc)
    subscription, plan = _expired_subscription(now)
    trial = SimpleNamespace(
        id=uuid4(),
        status="active",
        trial_days=3,
        started_at=now - timedelta(days=1),
        expires_at=now + timedelta(days=2),
    )
    db = _FakeDB([subscription], [trial, None], plan)

    result = _get_home_access_status(db, uuid4())

    assert result["access_status"] == "trial_active"
    assert result["message"] is None
    assert result["has_access"] is True
    assert result["trial"]["status"] == "active"


def test_home_access_status_reports_latest_expired_paid_period_after_trial():
    now = datetime.now(timezone.utc)
    subscription, plan = _expired_subscription(now)
    subscription.current_period_end = now - timedelta(days=1)
    trial = SimpleNamespace(
        id=uuid4(),
        status="expired",
        trial_days=3,
        started_at=now - timedelta(days=40),
        expires_at=now - timedelta(days=35),
    )
    db = _FakeDB([subscription], [None, trial], plan)

    result = _get_home_access_status(db, uuid4())

    assert result["access_status"] == "subscription_expired"
    assert result["message"] == "Your subscription has expired."
