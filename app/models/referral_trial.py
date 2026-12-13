import uuid
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.dialects.postgresql import UUID
from app.db.base import Base


class ReferralTrial(Base):
    __tablename__ = "referral_trials"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    referral_code_used = Column(String(30), nullable=False)
    campaign_source_identifier = Column(String(100))
    trial_days = Column(Integer, nullable=False)
    started_at = Column(DateTime(timezone=True))
    expires_at = Column(DateTime(timezone=True))
    status = Column(String(20), nullable=False, default="pending", server_default="pending")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class CampaignReferralPass(Base):
    __tablename__ = "campaign_referral_passes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    pass_code = Column(String(30), nullable=False, unique=True)
    source_identifier = Column(String(100), nullable=False, unique=True)
    campaign_name = Column(String(120), nullable=False)
    trial_days = Column(Integer, nullable=False, default=3, server_default="3")
    is_active = Column(Boolean, nullable=False, default=True, server_default="true")
    expires_at = Column(DateTime(timezone=True))
    max_uses = Column(Integer)
    uses_count = Column(Integer, nullable=False, default=0, server_default="0")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
