from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


CreatorApplicationStatus = Literal["pending", "approved", "rejected", "withdrawn"]
CreatorProfileStatus = Literal["approved", "suspended", "terminated"]


class AdminCreatorMarketingChannel(BaseModel):
    platform: str
    platform_username: str
    followers: int


class AdminCreatorApplicationItem(BaseModel):
    id: UUID
    account_id: UUID
    account_email: str
    account_phone_number: str | None = None
    display_name: str
    promotion_description: str | None = None
    status: CreatorApplicationStatus
    created_at: datetime
    reviewed_at: datetime | None = None
    review_notes: str | None = None
    marketing_channels: list[AdminCreatorMarketingChannel]


class AdminCreatorApplicationListResponse(BaseModel):
    success: bool = True
    total: int
    limit: int
    offset: int
    items: list[AdminCreatorApplicationItem]


class AdminCreatorReferralCode(BaseModel):
    id: UUID
    code: str
    is_active: bool
    created_at: datetime
    deactivated_at: datetime | None = None


class AdminAffiliatePayoutDetails(BaseModel):
    details_configured: bool
    method: str | None = None
    payout_method: str | None = None
    account_holder_name: str | None = None
    bank_name: str | None = None
    account_number: str | None = None
    branch_code: str | None = None
    payshap_phone: str | None = None


class AdminAffiliateItem(BaseModel):
    id: UUID
    account_id: UUID
    account_email: str
    account_phone_number: str | None = None
    status: CreatorProfileStatus
    approved_at: datetime
    created_at: datetime
    referral_codes: list[AdminCreatorReferralCode]
    payout: AdminAffiliatePayoutDetails


class AdminAffiliateListResponse(BaseModel):
    success: bool = True
    total: int
    limit: int
    offset: int
    items: list[AdminAffiliateItem]


class AdminApproveCreatorApplicationRequest(BaseModel):
    referral_code: str = Field(min_length=4, max_length=30)


class AdminRejectCreatorApplicationRequest(BaseModel):
    review_notes: str = Field(min_length=3, max_length=2000)


class AdminCreatorApplicationReviewResponse(BaseModel):
    success: bool = True
    message: str
    application_id: UUID
    status: Literal["approved", "rejected"]
    creator_profile_id: UUID | None = None
    referral_code: str | None = None
