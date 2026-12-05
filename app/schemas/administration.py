from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class AdminLoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class AdminIdentity(BaseModel):
    id: UUID
    email: EmailStr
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
