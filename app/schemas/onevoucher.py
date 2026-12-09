from uuid import UUID

from pydantic import BaseModel, Field


class OneVoucherCheckoutRequest(BaseModel):
    plan_id: UUID
    idempotency_key: str = Field(..., min_length=1, max_length=100)


class OneVoucherRedeemRequest(BaseModel):
    transaction_id: UUID
    # Keep this as a string so leading zeroes are preserved.
    pin: str = Field(..., min_length=16, max_length=16, pattern=r"^\d{16}$")
