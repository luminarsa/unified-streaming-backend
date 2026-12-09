import uuid

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


class OneVoucherPayment(Base):
    """
    One row per submitted 1Voucher PIN attempt.

    The raw 16-digit PIN is never stored. voucher_id contains its
    keyed HMAC-SHA-256 fingerprint for duplicate-redemption protection.
    """

    __tablename__ = "onevoucher_payments"

    entry_uuid = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    account_id = Column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    subscription_id = Column(
        UUID(as_uuid=True),
        ForeignKey("subscriptions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    plan_id = Column(
        UUID(as_uuid=True),
        ForeignKey("plans.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    payment_transaction_id = Column(
        UUID(as_uuid=True),
        ForeignKey("payment_transactions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # Keyed HMAC-SHA-256 fingerprint of the submitted PIN; never the PIN itself.
    voucher_id = Column(String(64), nullable=False, unique=True)

    redemption_state = Column(
        String(20),
        nullable=False,
        default="unredeemed",
        server_default="unredeemed",
    )

    redemption_status = Column(
        String(20),
        nullable=False,
        default="pending",
        server_default="pending",
    )

    provider_transaction_id = Column(String(200))
    redeemed_amount = Column(Numeric(12, 2))
    currency = Column(String(3), nullable=False, default="ZAR", server_default="ZAR")

    failure_code = Column(String(100))
    failure_message = Column(Text)

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        CheckConstraint(
            "redemption_state IN ('redeemed', 'unredeemed')",
            name="check_onevoucher_redemption_state",
        ),
        CheckConstraint(
            "redemption_status IN ('pending', 'successful', 'failed')",
            name="check_onevoucher_redemption_status",
        ),
        CheckConstraint(
            "redeemed_amount IS NULL OR redeemed_amount >= 0",
            name="check_onevoucher_redeemed_amount",
        ),
        CheckConstraint(
            "currency = 'ZAR'",
            name="check_onevoucher_currency_zar",
        ),
    )
