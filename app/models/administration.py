import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import UUID, JSONB

from app.db.base import Base


class AdminAccount(Base):
    """Independent administrator identity; never linked to customer accounts."""

    __tablename__ = "admin_accounts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = Column(String(320), unique=True, index=True, nullable=False)
    full_name = Column(String(120), nullable=False)
    password_hash = Column(Text, nullable=False)

    # super_admin, admin, or support. Permission enforcement will be expanded
    # when the management APIs are introduced.
    role = Column(String(30), nullable=False, default="admin", server_default="admin")
    status = Column(String(20), nullable=False, default="active", server_default="active")

    failed_login_attempts = Column(Integer, nullable=False, default=0, server_default="0")
    locked_until = Column(DateTime(timezone=True))
    last_login_at = Column(DateTime(timezone=True))
    password_changed_at = Column(DateTime(timezone=True))

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        CheckConstraint(
            "role IN ('super_admin', 'admin', 'support')",
            name="ck_admin_accounts_role",
        ),
        CheckConstraint(
            "status IN ('active', 'disabled')",
            name="ck_admin_accounts_status",
        ),
        CheckConstraint(
            "failed_login_attempts >= 0",
            name="ck_admin_accounts_failed_logins",
        ),
    )


class AdminSession(Base):
    """Revocable administrator login session. Only a SHA-256 token hash is stored."""

    __tablename__ = "admin_sessions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    admin_account_id = Column(
        UUID(as_uuid=True),
        ForeignKey("admin_accounts.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    token_hash = Column(String(64), unique=True, nullable=False, index=True)
    user_agent = Column(String(500))
    ip_address = Column(String(64))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_seen_at = Column(DateTime(timezone=True))
    expires_at = Column(DateTime(timezone=True), nullable=False)
    revoked_at = Column(DateTime(timezone=True))
    revoked_reason = Column(String(80))


class AdminAuditLog(Base):
    """Security and administration audit trail, separate from customer activity."""

    __tablename__ = "admin_audit_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    admin_account_id = Column(
        UUID(as_uuid=True),
        ForeignKey("admin_accounts.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    action = Column(String(100), nullable=False)
    details = Column(JSONB, nullable=False, default=dict, server_default="{}")
    ip_address = Column(String(64))
    user_agent = Column(String(500))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
