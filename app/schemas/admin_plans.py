from uuid import UUID
from pydantic import BaseModel, Field, ConfigDict


class AdminPlanUpdateRequest(BaseModel):
    category: str | None = Field(default=None, max_length=40)
    code: str | None = Field(default=None, min_length=1, max_length=40)
    name: str | None = Field(default=None, min_length=1, max_length=80)
    price_minor: int | None = Field(default=None, ge=0, strict=True)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    paypal_price: float | None = Field(default=None, ge=0)
    paypal_currency: str | None = Field(default=None, min_length=3, max_length=3)
    billing_interval: str | None = Field(default=None, max_length=20)
    max_simultaneous_streams: int | None = Field(default=None, ge=1, strict=True)
    entitlements: list[UUID] | None = None

    model_config = ConfigDict(extra="forbid")


class AdminPlanStatusRequest(BaseModel):
    is_active: bool
