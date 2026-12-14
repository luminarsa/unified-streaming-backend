from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict, model_validator


class AdminCampaignCreateRequest(BaseModel):
    campaign_name: str = Field(min_length=1, max_length=120)
    pass_code: str = Field(min_length=3, max_length=60)
    source_identifier: str = Field(min_length=1, max_length=100)
    trial_days: int = Field(default=3, ge=0, le=365)
    max_uses: int | None = Field(default=None, ge=1)
    expires_at: datetime | None = None

    @model_validator(mode="after")
    def expiry_must_be_timezone_aware(self):
        if self.expires_at is not None and self.expires_at.tzinfo is None:
            raise ValueError("expires_at must include a timezone.")
        return self


class AdminCampaignUpdateRequest(BaseModel):
    campaign_name: str | None = Field(default=None, min_length=1, max_length=120)
    trial_days: int | None = Field(default=None, ge=0, le=365)
    max_uses: int | None = Field(default=None, ge=1)
    expires_at: datetime | None = None
    clear_max_uses: bool = False
    clear_expires_at: bool = False

    @model_validator(mode="after")
    def validate_clear_fields(self):
        if self.max_uses is not None and self.clear_max_uses:
            raise ValueError("Do not provide max_uses and clear_max_uses together.")
        if self.expires_at is not None and self.clear_expires_at:
            raise ValueError("Do not provide expires_at and clear_expires_at together.")
        if self.expires_at is not None and self.expires_at.tzinfo is None:
            raise ValueError("expires_at must include a timezone.")
        return self


class AdminCampaignStatusRequest(BaseModel):
    is_active: bool
