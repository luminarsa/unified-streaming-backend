import secrets
from app.core.timezone import now_sast
from datetime import datetime, timedelta, timezone
from uuid import UUID

import jwt
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.administration import AdminAccount, AdminAuditLog, AdminSession
from app.utils.auth import hash_token, verify_password


JWT_ALGORITHM = "HS256"
MAX_FAILED_LOGINS = 5
LOCKOUT_MINUTES = 15


def _now() -> datetime:
    return now_sast()


def _admin_signing_secret() -> str:
    secret = settings.admin_jwt_secret
    if not secret or len(secret) < 32:
        raise HTTPException(
            status_code=503,
            detail={"code": "ADMIN_AUTH_NOT_CONFIGURED"},
        )

    # A separate environment variable is not enough if it has accidentally
    # been configured to the customer signing key.
    from app.utils import auth as customer_auth

    if customer_auth.JWT_SECRET_KEY and secrets.compare_digest(
        secret, customer_auth.JWT_SECRET_KEY
    ):
        raise HTTPException(
            status_code=503,
            detail={"code": "ADMIN_JWT_SECRET_MUST_BE_SEPARATE"},
        )
    return secret


def _audit(
    db: Session,
    admin_account_id: UUID | None,
    action: str,
    ip_address: str | None,
    user_agent: str | None,
    details: dict | None = None,
) -> None:
    db.add(
        AdminAuditLog(
            admin_account_id=admin_account_id,
            action=action,
            ip_address=ip_address,
            user_agent=user_agent,
            details=details or {},
        )
    )


def login_admin(
    db: Session,
    email: str,
    password: str,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> dict:
    # Validate configuration before processing credentials.
    secret = _admin_signing_secret()
    normalized_email = email.strip().lower()

    admin = db.scalar(
        select(AdminAccount).where(AdminAccount.email == normalized_email)
    )
    now = _now()

    # Keep the response identical for unknown, disabled, locked and incorrect
    # credentials so the endpoint does not disclose which emails are admins.
    invalid_credentials = HTTPException(
        status_code=401,
        detail={"code": "INVALID_ADMIN_CREDENTIALS"},
    )

    if admin is None or admin.status != "active":
        raise invalid_credentials

    if admin.locked_until and admin.locked_until > now:
        raise invalid_credentials

    if not verify_password(password, admin.password_hash):
        admin.failed_login_attempts += 1
        if admin.failed_login_attempts >= MAX_FAILED_LOGINS:
            admin.locked_until = now + timedelta(minutes=LOCKOUT_MINUTES)
            admin.failed_login_attempts = 0
        _audit(
            db,
            admin.id,
            "admin.login_failed",
            ip_address,
            user_agent,
        )
        db.commit()
        raise invalid_credentials

    admin.failed_login_attempts = 0
    admin.locked_until = None
    admin.last_login_at = now

    session_hours = max(1, min(int(settings.admin_session_hours), 24))
    expires_at = now + timedelta(hours=session_hours)
    raw_token = jwt.encode(
        {
            "sub": str(admin.id),
            "token_type": "admin",
            "iat": now,
            "exp": expires_at,
            "jti": secrets.token_urlsafe(24),
        },
        secret,
        algorithm=JWT_ALGORITHM,
    )

    db.add(
        AdminSession(
            admin_account_id=admin.id,
            token_hash=hash_token(raw_token),
            ip_address=ip_address,
            user_agent=(user_agent or "")[:500] or None,
            expires_at=expires_at,
        )
    )
    _audit(db, admin.id, "admin.login_succeeded", ip_address, user_agent)
    db.commit()
    db.refresh(admin)

    return {
        "access_token": raw_token,
        "token_type": "bearer",
        "expires_at": expires_at,
        "admin": admin,
    }


def authenticate_admin_token(db: Session, raw_token: str) -> dict:
    if not raw_token:
        raise HTTPException(status_code=401, detail={"code": "INVALID_ADMIN_TOKEN"})

    secret = _admin_signing_secret()
    try:
        payload = jwt.decode(
            raw_token,
            secret,
            algorithms=[JWT_ALGORITHM],
            options={"require": ["sub", "token_type", "iat", "exp", "jti"]},
        )
        if payload.get("token_type") != "admin":
            raise jwt.InvalidTokenError("Wrong token type")
        admin_id = UUID(str(payload["sub"]))
    except (jwt.InvalidTokenError, ValueError, TypeError, KeyError):
        raise HTTPException(status_code=401, detail={"code": "INVALID_ADMIN_TOKEN"})

    session = db.scalar(
        select(AdminSession).where(
            AdminSession.token_hash == hash_token(raw_token),
            AdminSession.revoked_at.is_(None),
            AdminSession.expires_at > _now(),
        )
    )
    if session is None or session.admin_account_id != admin_id:
        raise HTTPException(
            status_code=401,
            detail={"code": "ADMIN_SESSION_INVALID_OR_EXPIRED"},
        )

    admin = db.get(AdminAccount, admin_id)
    if admin is None or admin.status != "active":
        raise HTTPException(status_code=401, detail={"code": "ADMIN_ACCOUNT_DISABLED"})

    # Avoid writing on every API request; refresh last_seen at most every 5 min.
    now = _now()
    if session.last_seen_at is None or (now - session.last_seen_at).total_seconds() >= 300:
        session.last_seen_at = now
        db.commit()

    return {"admin": admin, "session": session}


def logout_admin(
    db: Session,
    auth_context: dict,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> None:
    session = auth_context["session"]
    if session.revoked_at is None:
        session.revoked_at = _now()
        session.revoked_reason = "logout"
        _audit(
            db,
            auth_context["admin"].id,
            "admin.logout",
            ip_address,
            user_agent,
            {"session_id": str(session.id)},
        )
        db.commit()
