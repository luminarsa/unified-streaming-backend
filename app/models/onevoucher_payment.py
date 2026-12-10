import uuid

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Numeric, String, Text, Boolean, func
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


class OneVoucherPayment(Base):
    """One customer voucher submission, encrypted at rest pending admin review."""

    __tablename__ = "onevoucher_payments"

    entry_uuid = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    subscription_id = Column(UUID(as_uuid=True), ForeignKey("subscriptions.id", ondelete="CASCADE"), nullable=False, index=True)
    plan_id = Column(UUID(as_uuid=True), ForeignKey("plans.id", ondelete="RESTRICT"), nullable=False, index=True)
    payment_transaction_id = Column(UUID(as_uuid=True), ForeignKey("payment_transactions.id", ondelete="CASCADE"), nullable=False, index=True)

    # HMAC fingerprint supports duplicate detection; Fernet ciphertext is reversible only with the secret key.
    voucher_id = Column(String(64), nullable=False, unique=True)
    voucher_pin_encrypted = Column(Text, nullable=True)

    redemption_state = Column(String(20), nullable=False, default="unredeemed", server_default="unredeemed")
    redemption_status = Column(String(30), nullable=False, default="pending", server_default="pending")
    provider_transaction_id = Column(String(200))
    redeemed_amount = Column(Numeric(12, 2))
    currency = Column(String(3), nullable=False, default="ZAR", server_default="ZAR")
    failure_code = Column(String(100))
    failure_message = Column(Text)

    admin_reviewed = Column(Boolean, nullable=False, default=False, server_default="false")
    reviewed_by_admin_id = Column(UUID(as_uuid=True), ForeignKey("admin_accounts.id", ondelete="SET NULL"))
    reviewed_at = Column(DateTime(timezone=True))
    admin_notes = Column(Text)
    strike_applied = Column(Boolean, nullable=False, default=False, server_default="false")
    strike_reversed = Column(Boolean, nullable=False, default=False, server_default="false")

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint("redemption_state IN ('redeemed', 'unredeemed')", name="check_onevoucher_redemption_state"),
        CheckConstraint("redemption_status IN ('pending', 'successful', 'failed', 'invalidated')", name="check_onevoucher_redemption_status"),
        CheckConstraint("redeemed_amount IS NULL OR redeemed_amount >= 0", name="check_onevoucher_redeemed_amount"),
        CheckConstraint("currency = 'ZAR'", name="check_onevoucher_currency_zar"),
    )



class OneVoucherVoucherRegistry(Base):
    """Permanent record of every voucher PIN ever accepted for submission.

    This table intentionally has no cascading foreign keys. Its fingerprints
    must survive account, subscription, and payment deletion.
    """

    __tablename__ = "onevoucher_voucher_registry"

    voucher_fingerprint = Column(String(64), primary_key=True)
    first_account_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    first_subscription_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    first_payment_transaction_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    first_submitted_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
