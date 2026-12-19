from uuid import UUID

from pydantic import BaseModel, Field


class AdminAccountSubscriptionCreateRequest(BaseModel):
    plan_id: UUID
    voucher_id: str | None = Field(default=None, max_length=64)


class AdminAccountTrialCreateRequest(BaseModel):
    trial_days: int = Field(default=3, ge=1, le=90)
