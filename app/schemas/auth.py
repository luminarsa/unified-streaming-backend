
from datetime import datetime
from uuid import UUID
import re

from pydantic import (
    BaseModel,
    Field,
    ConfigDict,
    field_validator,
    model_validator,
)
from typing import Literal

from pydantic import BaseModel, Field, ConfigDict, field_validator


# =================================================
# REGISTRATION SCHEMAS
# =================================================

class PrimaryProfileCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60)

    is_kids_profile: bool = False

    avatar_url: str | None = Field(
        default=None,
        max_length=500,
    )

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        value = value.strip()

        if not value:
            raise ValueError("Profile name cannot be empty.")

        return value

class ProfileCreateRequest(BaseModel):

    name: str = Field(min_length=1, max_length=60)

    is_kids_profile: bool = False

    avatar_url: str | None = Field(
        default=None,
        max_length=500,
    )

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        value = value.strip()

        if not value:
            raise ValueError("Profile name cannot be empty.")

        return value


class ProfileCreateResponseData(BaseModel):

    id: UUID
    account_id: UUID

    name: str
    avatar_url: str | None

    is_kids_profile: bool

    created_at: datetime


class ProfileCreateResponse(BaseModel):

    success: bool
    message: str
    data: ProfileCreateResponseData

class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)

    phone_number: str = Field(
        min_length=9,
        max_length=20,
    )

    password: str = Field(
        min_length=10,
        max_length=128,
    )

    confirm_password: str = Field(
        min_length=10,
        max_length=128,
    )

    referral_code: str | None = Field(
        default=None,
        min_length=3,
        max_length=30,
    )

    primary_profile: PrimaryProfileCreate

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        value = value.strip().lower()

        if not re.fullmatch(
            r"[^@\s]+@[^@\s]+\.[^@\s]+",
            value,
        ):
            raise ValueError("Please provide a valid email address.")

        return value

    @field_validator("phone_number")
    @classmethod
    def validate_phone_number(cls, value: str) -> str:
        value = re.sub(r"[\\s().-]", "", value.strip())

        # Accept common South African local and international dialling
        # formats, then persist one canonical E.164 representation.
        digits = re.sub(r"\\D", "", value)
        if re.fullmatch(r"0[1-9]\\d{8}", digits):
            value = "+27" + digits[1:]
        elif re.fullmatch(r"0027[1-9]\\d{8}", digits):
            value = "+" + digits[2:]
        elif value.startswith("+") and re.fullmatch(r"\\+[1-9]\\d{7,14}", value):
            pass
        else:
            raise ValueError(
                "Phone number must be a valid international number. "
                "South African numbers may be entered as 0821234567 or +27821234567."
            )

        return value

    @field_validator("referral_code")
    @classmethod
    def clean_referral_code(cls, value: str | None) -> str | None:
        if value is None:
            return None

        value = value.strip().upper()

        return value or None

    @model_validator(mode="after")
    def validate_password_confirmation(self):
        if self.password != self.confirm_password:
            raise ValueError("Passwords do not match.")

        return self


class VerifyRegistrationRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)

    verification_code: str = Field(
        min_length=6,
        max_length=6,
        pattern=r"^\d{6}$",
    )

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.strip().lower()


class ResendVerificationRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.strip().lower()


# =================================================
# REGISTRATION RESPONSE SCHEMAS
# =================================================

class RegistrationResponse(BaseModel):
    success: bool
    message: str
    email: str
    verification_required: bool
    expires_in_minutes: int


class RegistrationVerificationResponse(BaseModel):
    success: bool
    message: str
    access_token: str
    token_type: str = "bearer"
    expires_at: str
    account_id: str
    profile_selection_required: bool


class ResendVerificationResponse(BaseModel):
    success: bool
    message: str
    expires_in_minutes: int


# =================================================
# LOGIN AND PROFILE SELECTION
# =================================================

class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=128)
    revoke_session_id: UUID | None = None

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.strip().lower()

from pydantic import BaseModel, Field


# =================================================
# PASSWORD RESET
# =================================================

class ForgotPasswordRequest(BaseModel):
    email: str


class ResetPasswordRequest(BaseModel):
    email: str

    verification_code: str = Field(
        min_length=6,
        max_length=6,
        pattern=r"^[0-9]{6}$",
    )

    new_password: str = Field(
        min_length=8,
        max_length=128,
    )

class SelectProfileRequest(BaseModel):
    profile_id: UUID


class ProfileSummary(BaseModel):
    id: UUID
    name: str
    is_kids_profile: bool
    avatar_key: str | None = None

    model_config = ConfigDict(from_attributes=True)


class AccountSummary(BaseModel):
    id: UUID
    email: str
    status: str


class SubscriptionSummary(BaseModel):
    plan_code: str
    plan_name: str
    status: str
    price_minor: int
    currency: str
    billing_interval: str
    current_period_start: datetime | None = None
    current_period_end: datetime | None = None


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    session_id: UUID
    account: AccountSummary
    active_profile: ProfileSummary
    subscription: SubscriptionSummary | None = None


# =================================================
# SESSION SCHEMAS
# =================================================

class SessionSummary(BaseModel):
    id: UUID
    device_name: str | None = None
    user_agent: str | None = None
    created_at: datetime
    last_seen_at: datetime | None = None
    expires_at: datetime
    current: bool = False


class SessionListResponse(BaseModel):
    sessions: list[SessionSummary]
    max_devices: int
    active_devices: int


# =================================================
# PLAN AND SUBSCRIPTION SCHEMAS
# =================================================

class PlanResponse(BaseModel):
    code: str
    name: str
    price_minor: int
    currency: str
    billing_interval: str
    max_devices: int
    is_active: bool


class CurrentSubscriptionResponse(BaseModel):
    subscription: SubscriptionSummary | None


class SelectPlanRequest(BaseModel):
    plan_code: str = Field(min_length=2, max_length=40)


# =================================================
# DEVICE REGISTRATION
# =================================================


class DeviceRegisterRequest(BaseModel):
    device_installation_id: UUID
    device_type: str = Field(min_length=2, max_length=30)

    @field_validator("device_type")
    @classmethod
    def clean_device_type(cls, value: str) -> str:
        value = value.strip().lower()

        if not value:
            raise ValueError("Device type cannot be empty.")

        return value


class DeviceResponse(BaseModel):
    id: UUID
    device_installation_id: UUID
    device_name: str
    device_type: str
    is_name_confirmed: bool
    locked_profile_id: UUID | None = None
    locked_profile: ProfileSummary | None = None
    last_seen_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class DeviceRegisterResponse(BaseModel):
    success: bool
    message: str
    requires_name: bool
    device: DeviceResponse

class DeviceListResponse(BaseModel):
    devices: list[DeviceResponse]
    total_devices: int


# =================================================
# DEVICE MANAGEMENT
# =================================================

class RenameDeviceRequest(BaseModel):
    device_name: str = Field(
        min_length=1,
        max_length=120,
    )

    @field_validator("device_name")
    @classmethod
    def clean_device_name(cls, value: str) -> str:
        value = value.strip()

        if not value:
            raise ValueError("Device name cannot be empty.")

        return value


class RenameDeviceResponse(BaseModel):
    success: bool
    message: str
    device: DeviceResponse


# =================================================
# PROFILE LOCK MANAGEMENT
# =================================================

class SetDeviceProfileLockRequest(BaseModel):
    # Supply a profile UUID to lock the device.
    # Supply null to remove the existing lock.
    profile_id: UUID | None = None

    # Short-lived authorization grant issued after PIN verification.
    authorization_grant: str = Field(
        min_length=20,
        max_length=2000,
    )


class SetDeviceProfileLockResponse(BaseModel):
    success: bool
    message: str
    device: DeviceResponse


# =================================================
# PROFILE LOCK PIN
# =================================================

class CreateProfileLockPinRequest(BaseModel):
    pin: str = Field(
        min_length=6,
        max_length=6,
        pattern=r"^\d{6}$",
    )


class ChangeProfileLockPinRequest(BaseModel):
    current_pin: str = Field(
        min_length=6,
        max_length=6,
        pattern=r"^\d{6}$",
    )

    new_pin: str = Field(
        min_length=6,
        max_length=6,
        pattern=r"^\d{6}$",
    )


class ProfileLockPinResponse(BaseModel):
    success: bool
    message: str


class VerifyProfileLockPinRequest(BaseModel):
    pin: str = Field(
        min_length=6,
        max_length=6,
        pattern=r"^\d{6}$",
    )

    device_id: UUID

    operation: Literal["set_profile_lock"]


class VerifyProfileLockPinResponse(BaseModel):
    success: bool
    message: str

    authorization_grant: str

    expires_in_seconds: int
