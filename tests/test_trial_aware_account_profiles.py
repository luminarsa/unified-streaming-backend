from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.services import auth as auth_service


def _profile_creation_db(active_trial):
    db = MagicMock()
    now = datetime(2026, 12, 20, 12, 0)
    session = SimpleNamespace(
        revoked_at=None,
        expires_at=now + timedelta(hours=1),
    )
    account = SimpleNamespace(status="active")

    db.scalar.side_effect = [
        session,       # authenticated session
        account,       # locked account
        active_trial,  # current active trial, if any
        1,             # existing primary profile
    ]
    db.execute.return_value.first.return_value = None
    return db, now


def test_active_trial_account_can_create_additional_profile(monkeypatch):
    now = datetime(2026, 12, 20, 12, 0)
    trial = SimpleNamespace(
        status="active",
        started_at=now - timedelta(minutes=1),
        expires_at=now + timedelta(days=3),
    )
    db, _ = _profile_creation_db(trial)

    monkeypatch.setattr(
        auth_service,
        "decode_access_token",
        lambda **kwargs: {"account_id": str(uuid4())},
    )
    monkeypatch.setattr(auth_service, "hash_token", lambda value: "token-hash")
    monkeypatch.setattr(auth_service, "now_sast", lambda: now)

    result = auth_service.create_profile(
        db=db,
        raw_token="test-token",
        name="Family",
    )

    assert result["success"] is True
    assert result["message"] == "Profile created successfully."
    db.add.assert_called_once()
    db.commit.assert_called_once()


def test_account_without_active_trial_or_paid_subscription_cannot_create_profile(monkeypatch):
    now = datetime(2026, 12, 20, 12, 0)
    db, _ = _profile_creation_db(None)

    monkeypatch.setattr(
        auth_service,
        "decode_access_token",
        lambda **kwargs: {"account_id": str(uuid4())},
    )
    monkeypatch.setattr(auth_service, "hash_token", lambda value: "token-hash")
    monkeypatch.setattr(auth_service, "now_sast", lambda: now)

    with pytest.raises(HTTPException) as exc:
        auth_service.create_profile(
            db=db,
            raw_token="test-token",
            name="Family",
        )

    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "ACTIVE_SUBSCRIPTION_REQUIRED"
    db.add.assert_not_called()
