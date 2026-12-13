import uuid

from sqlalchemy import (
    Boolean, CheckConstraint, Column, DateTime, ForeignKey,
    Integer, Numeric, String, Text, UniqueConstraint, func
)
from sqlalchemy.dialects.postgresql import UUID, JSONB
from app.db.base import Base


class CreatorApplication(Base):
    __tablename__ = "creator_applications"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    display_name = Column(String(120), nullable=False)
    promotion_description = Column(Text)
    status = Column(String(20), nullable=False, default="pending", server_default="pending")
    reviewed_by_account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"))
    reviewed_at = Column(DateTime(timezone=True))
    review_notes = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint("status IN ('pending','approved','rejected','withdrawn')", name="ck_creator_application_status"),
    )


class CreatorProfile(Base):
    __tablename__ = "creator_profiles"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    status = Column(String(20), nullable=False, default="approved", server_default="approved")
    approved_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    suspended_at = Column(DateTime(timezone=True))
    terminated_at = Column(DateTime(timezone=True))
    debt_balance_zar = Column(Numeric(12, 2), nullable=False, default=0, server_default="0")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint("status IN ('approved','suspended','terminated')", name="ck_creator_profile_status"),
        CheckConstraint("debt_balance_zar >= 0", name="ck_creator_profile_debt_nonnegative"),
    )


class CreatorReferralCode(Base):
    __tablename__ = "creator_referral_codes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    creator_id = Column(UUID(as_uuid=True), ForeignKey("creator_profiles.id", ondelete="CASCADE"), nullable=False, index=True)
    code = Column(String(30), nullable=False, unique=True)
    trial_days = Column(Integer, nullable=False, default=3, server_default="3")
    is_active = Column(Boolean, nullable=False, default=True, server_default="true")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    deactivated_at = Column(DateTime(timezone=True))


class ReferralAttribution(Base):
    __tablename__ = "referral_attributions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    referred_account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    creator_id = Column(UUID(as_uuid=True), ForeignKey("creator_profiles.id", ondelete="RESTRICT"), nullable=False, index=True)
    referral_code_id = Column(UUID(as_uuid=True), ForeignKey("creator_referral_codes.id", ondelete="RESTRICT"), nullable=False)
    attributed_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    risk_flag = Column(Boolean, nullable=False, default=False, server_default="false")
    risk_reason = Column(String(200))


class CreatorCommissionLedger(Base):
    __tablename__ = "creator_commission_ledger"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    creator_id = Column(UUID(as_uuid=True), ForeignKey("creator_profiles.id", ondelete="RESTRICT"), nullable=False, index=True)
    referred_account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False, index=True)
    referral_attribution_id = Column(UUID(as_uuid=True), ForeignKey("referral_attributions.id", ondelete="RESTRICT"), nullable=False)
    payment_transaction_id = Column(UUID(as_uuid=True), ForeignKey("payment_transactions.id", ondelete="RESTRICT"), nullable=True, unique=True)
    cycle_number = Column(Integer, nullable=False)
    commission_rate = Column(Numeric(6, 4), nullable=False)
    captured_amount = Column(Numeric(12, 2), nullable=False)
    commission_amount = Column(Numeric(12, 2), nullable=False)
    currency = Column(String(3), nullable=False)
    fx_rate_to_zar = Column(Numeric(18, 8), nullable=True)
    commission_amount_zar = Column(Numeric(12, 2), nullable=True)
    status = Column(String(20), nullable=False, default="available", server_default="available")
    reversal_of_id = Column(UUID(as_uuid=True), ForeignKey("creator_commission_ledger.id", ondelete="RESTRICT"))
    description = Column(String(250))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint("cycle_number BETWEEN 1 AND 3", name="ck_creator_commission_cycle"),
        CheckConstraint("commission_rate >= 0 AND commission_rate <= 1", name="ck_creator_commission_rate"),
        CheckConstraint("captured_amount >= 0 AND commission_amount >= 0", name="ck_creator_commission_amounts"),
        CheckConstraint("status IN ('pending','available','reserved','paid','reversed','offset')", name="ck_creator_commission_status"),
    )


class CreatorBenefitPeriod(Base):
    __tablename__ = "creator_benefit_periods"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    creator_id = Column(UUID(as_uuid=True), ForeignKey("creator_profiles.id", ondelete="CASCADE"), nullable=False, index=True)
    subscription_id = Column(UUID(as_uuid=True), ForeignKey("subscriptions.id", ondelete="SET NULL"))
    period_start = Column(DateTime(timezone=True), nullable=False)
    period_end = Column(DateTime(timezone=True), nullable=False)
    qualifying_referrals = Column(Integer, nullable=False, default=0, server_default="0")
    renewed = Column(Boolean, nullable=False, default=False, server_default="false")
    processed_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint("creator_id", "period_start", name="uq_creator_benefit_period_start"),
        CheckConstraint("period_end > period_start", name="ck_creator_benefit_period_dates"),
        CheckConstraint("qualifying_referrals >= 0", name="ck_creator_benefit_referrals"),
    )


class CreatorPayoutBatch(Base):
    __tablename__ = "creator_payout_batches"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    batch_key = Column(String(80), nullable=False, unique=True)
    period_start = Column(DateTime(timezone=True), nullable=False)
    period_end = Column(DateTime(timezone=True), nullable=False)
    status = Column(String(20), nullable=False, default="prepared", server_default="prepared")
    usd_to_zar_rate = Column(Numeric(18, 8), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    exported_at = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("status IN ('prepared','exported','completed','cancelled')", name="ck_creator_payout_batch_status"),
    )


class CreatorPayoutItem(Base):
    __tablename__ = "creator_payout_items"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    batch_id = Column(UUID(as_uuid=True), ForeignKey("creator_payout_batches.id", ondelete="CASCADE"), nullable=False, index=True)
    creator_id = Column(UUID(as_uuid=True), ForeignKey("creator_profiles.id", ondelete="RESTRICT"), nullable=False, index=True)
    amount = Column(Numeric(12, 2), nullable=False)
    currency = Column(String(3), nullable=False)
    payout_method = Column(String(30))
    payout_reference = Column(String(200))
    failure_reason = Column(Text)
    status = Column(String(20), nullable=False, default="reserved", server_default="reserved")
    paid_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint("batch_id", "creator_id", "currency", name="uq_creator_payout_batch_creator_currency"),
        CheckConstraint("amount >= 100", name="ck_creator_payout_minimum"),
        CheckConstraint("status IN ('reserved','paid','failed','cancelled')", name="ck_creator_payout_item_status"),
    )


class CreatorPayoutAllocation(Base):
    __tablename__ = "creator_payout_allocations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    payout_item_id = Column(UUID(as_uuid=True), ForeignKey("creator_payout_items.id", ondelete="CASCADE"), nullable=False, index=True)
    commission_entry_id = Column(UUID(as_uuid=True), ForeignKey("creator_commission_ledger.id", ondelete="RESTRICT"), nullable=True, unique=True)
    bonus_entry_id = Column(UUID(as_uuid=True), ForeignKey("creator_milestone_bonuses.id", ondelete="RESTRICT"), nullable=True, unique=True)
    amount = Column(Numeric(12, 2), nullable=False)

    __table_args__ = (
        CheckConstraint(
            "(commission_entry_id IS NOT NULL AND bonus_entry_id IS NULL) OR "
            "(commission_entry_id IS NULL AND bonus_entry_id IS NOT NULL)",
            name="ck_creator_payout_allocation_one_source",
        ),
    )


class CreatorAuditLog(Base):
    __tablename__ = "creator_audit_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    creator_id = Column(UUID(as_uuid=True), ForeignKey("creator_profiles.id", ondelete="SET NULL"), index=True)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), index=True)
    action = Column(String(80), nullable=False)
    details = Column(JSONB, nullable=False, default=dict, server_default="{}")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class CreatorPayoutProfile(Base):
    __tablename__ = "creator_payout_profiles"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    creator_id = Column(UUID(as_uuid=True), ForeignKey("creator_profiles.id", ondelete="CASCADE"), nullable=False, unique=True)
    payout_method = Column(String(30), nullable=False)
    account_holder_name = Column(String(160), nullable=False)
    bank_name = Column(String(100))
    account_number_encrypted = Column(Text)
    branch_code = Column(String(20))
    payshap_phone_encrypted = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint("payout_method IN ('payshap','capitec','eft')", name="ck_creator_payout_profile_method"),
    )


class CreatorApplicationMarketingChannel(Base):
    __tablename__ = "creator_application_marketing_channels"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    application_id = Column(
        UUID(as_uuid=True),
        ForeignKey("creator_applications.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    platform = Column(String(20), nullable=False)
    platform_username = Column(String(100), nullable=False)
    followers = Column(Integer, nullable=False)

    __table_args__ = (
        UniqueConstraint("application_id", "platform", name="uq_creator_application_marketing_platform"),
        CheckConstraint(
            "platform IN ('tiktok','facebook','instagram','twitch','kick')",
            name="ck_creator_application_marketing_platform",
        ),
        CheckConstraint("followers >= 0", name="ck_creator_application_marketing_followers"),
    )


class CreatorMilestoneBonus(Base):
    """One-time ZAR cash bonus awarded when an affiliate reaches a paid-referral milestone."""

    __tablename__ = "creator_milestone_bonuses"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    creator_id = Column(UUID(as_uuid=True), ForeignKey("creator_profiles.id", ondelete="RESTRICT"), nullable=False, index=True)
    milestone_count = Column(Integer, nullable=False)
    amount_zar = Column(Numeric(12, 2), nullable=False)
    status = Column(String(20), nullable=False, default="unclaimed", server_default="unclaimed")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    claimed_at = Column(DateTime(timezone=True))
    paid_at = Column(DateTime(timezone=True))
    reversed_at = Column(DateTime(timezone=True))
    reversal_reason = Column(Text)

    __table_args__ = (
        UniqueConstraint("creator_id", "milestone_count", name="uq_creator_milestone_bonus"),
        CheckConstraint("milestone_count IN (50,200,500)", name="ck_creator_milestone_count"),
        CheckConstraint("amount_zar > 0", name="ck_creator_milestone_amount"),
        CheckConstraint("status IN ('unclaimed','available','reserved','paid','offset','reversed','superseded')", name="ck_creator_milestone_status"),
    )
