from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
import pytest
from fastapi import HTTPException
from unittest.mock import MagicMock

from app.core.config import settings
from app.schemas.administration import AdminLoginRequest
from app.services.administration_auth import (
    JWT_ALGORITHM,
    _admin_signing_secret,
    authenticate_admin_token,
)


def test_admin_secret_must_be_configured_and_long_enough(monkeypatch):
    monkeypatch.setattr(settings, "admin_jwt_secret", "")
    with pytest.raises(HTTPException) as error:
        _admin_signing_secret()
    assert error.value.status_code == 503
    assert error.value.detail["code"] == "ADMIN_AUTH_NOT_CONFIGURED"


def test_admin_secret_must_not_match_customer_secret(monkeypatch):
    from app.utils import auth as customer_auth

    shared_secret = "x" * 48
    monkeypatch.setattr(settings, "admin_jwt_secret", shared_secret)
    monkeypatch.setattr(customer_auth, "JWT_SECRET_KEY", shared_secret)

    with pytest.raises(HTTPException) as error:
        _admin_signing_secret()
    assert error.value.status_code == 503
    assert error.value.detail["code"] == "ADMIN_JWT_SECRET_MUST_BE_SEPARATE"


def test_customer_token_is_rejected_by_admin_auth(monkeypatch):
    from app.utils import auth as customer_auth

    admin_secret = "a" * 48
    customer_secret = "c" * 48
    monkeypatch.setattr(settings, "admin_jwt_secret", admin_secret)
    monkeypatch.setattr(customer_auth, "JWT_SECRET_KEY", customer_secret)

    customer_token = jwt.encode(
        {
            "account_id": str(uuid4()),
            "iat": datetime.now(timezone.utc),
            "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
            "jti": "customer-token",
        },
        customer_secret,
        algorithm=JWT_ALGORITHM,
    )

    with pytest.raises(HTTPException) as error:
        authenticate_admin_token(MagicMock(), customer_token)
    assert error.value.status_code == 401
    assert error.value.detail["code"] == "INVALID_ADMIN_TOKEN"


def test_admin_token_is_rejected_by_customer_auth(monkeypatch):
    from app.utils import auth as customer_auth

    admin_secret = "a" * 48
    customer_secret = "c" * 48
    monkeypatch.setattr(settings, "admin_jwt_secret", admin_secret)
    monkeypatch.setattr(customer_auth, "JWT_SECRET_KEY", customer_secret)

    admin_token = jwt.encode(
        {
            "sub": str(uuid4()),
            "token_type": "admin",
            "iat": datetime.now(timezone.utc),
            "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
            "jti": "admin-token",
        },
        admin_secret,
        algorithm=JWT_ALGORITHM,
    )

    with pytest.raises(HTTPException) as error:
        customer_auth.decode_access_token(MagicMock(), admin_token)
    assert error.value.status_code == 401


def test_admin_login_email_is_normalized():
    payload = AdminLoginRequest(
        email="  ADMIN@EXAMPLE.COM ",
        password="correct horse battery staple",
    )
    assert payload.email == "admin@example.com"


def test_admin_login_rejects_malformed_email():
    with pytest.raises(ValueError):
        AdminLoginRequest(email="not-an-email", password="password")
