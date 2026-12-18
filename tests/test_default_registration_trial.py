from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.services import referral_trials
from app.services.devices import register_device


def test_registration_without_promo_code_still_creates_three_day_trial(monkeypatch):
    db = MagicMock()
    account = SimpleNamespace(id=uuid4(), referral_code_used=None, campaign_source_identifier=None)
    monkeypatch.setattr(referral_trials, "now_sast", lambda: datetime(2026, 12, 18, 12, 0))

    trial = referral_trials.apply_registration_referral(db, account, None)

    assert trial.trial_days == 3
    assert trial.status == "pending"
    assert trial.referral_code_used is None
    assert trial.campaign_source_identifier is None
    assert account.referral_code_used is None
    assert account.campaign_source_identifier is None
    db.add.assert_called_once_with(trial)


def test_valid_campaign_code_tracks_source_but_keeps_default_three_days(monkeypatch):
    db = MagicMock()
    account = SimpleNamespace(id=uuid4(), referral_code_used=None, campaign_source_identifier=None)
    campaign = SimpleNamespace(
        is_active=True,
        expires_at=None,
        max_uses=None,
        uses_count=4,
        source_identifier="tiktok-december",
        trial_days=14,
    )
    db.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = campaign
    monkeypatch.setattr(referral_trials, "now_sast", lambda: datetime(2026, 12, 18, 12, 0))

    trial = referral_trials.apply_registration_referral(db, account, "  TIKTOK-DECEMBER ")

    assert trial.trial_days == 3
    assert trial.referral_code_used == "TIKTOKDECEMBER"
    assert trial.campaign_source_identifier == "tiktok-december"
    assert campaign.uses_count == 5
    assert account.campaign_source_identifier == "tiktok-december"


def test_invalid_promo_code_does_not_remove_default_trial(monkeypatch):
    db = MagicMock()
    campaign_query = MagicMock()
    campaign_query.filter.return_value.with_for_update.return_value.first.return_value = None
    creator_query = MagicMock()
    creator_query.join.return_value.filter.return_value.first.return_value = None
    db.query.side_effect = [campaign_query, creator_query]
    account = SimpleNamespace(id=uuid4(), referral_code_used=None, campaign_source_identifier=None)
    monkeypatch.setattr(referral_trials, "now_sast", lambda: datetime(2026, 12, 18, 12, 0))

    trial = referral_trials.apply_registration_referral(db, account, "NOT-A-REAL-CODE")

    assert trial.trial_days == 3
    assert trial.status == "pending"
    assert trial.referral_code_used is None
    assert trial.campaign_source_identifier is None


def test_second_device_is_rejected_during_trial(monkeypatch):
    db = MagicMock()
    account_id = uuid4()
    active_trial = SimpleNamespace()
    db.scalar.side_effect = [
        SimpleNamespace(id=account_id),  # locked account row
        active_trial,                    # active trial
        None,                             # no active paid subscription
        None,                             # requested installation not registered
        1,                                # one other device is already registered
    ]
    monkeypatch.setattr("app.services.devices.now_sast", lambda: datetime(2026, 12, 18, 12, 0))

    with pytest.raises(HTTPException) as exc:
        register_device(db, account_id, uuid4(), "browser")

    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "TRIAL_DEVICE_LIMIT_REACHED"
    assert exc.value.detail["max_devices"] == 1
    db.execute.assert_not_called()
