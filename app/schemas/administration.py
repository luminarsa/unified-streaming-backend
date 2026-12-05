from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _validate_email(value: str) -> str:
    value = value.strip().lower()
    if len(value) > 320 or "@" not in value:
        raise ValueError("A valid email address is required.")
    local, separator, domain = value.partition("@")
    if not separator or not local or "." not in domain or domain.startswith(".") or domain.endswith("."):
        raise ValueError("A valid email address is required.")
    return value


class AdminLoginRequest(BaseModel):
    email: str = Field(min_length=5, max_length=320)
    password: str = Field(min_length=1, max_length=256)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return _validate_email(value)


class AdminIdentity(BaseModel):
    id: UUID
    email: str
    full_name: str
    role: Literal["super_admin", "admin", "support"]
    status: Literal["active", "disabled"]
    last_login_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)


class AdminLoginResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime
    admin: AdminIdentity


class AdminMeResponse(BaseModel):
    admin: AdminIdentity


class AdminLogoutResponse(BaseModel):
    success: bool
    message: str
