import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class AdminSendEmailRequest(BaseModel):
    recipient: str = Field(min_length=3, max_length=320)
    sender_handle: str = Field(min_length=1, max_length=40)
    subject: str = Field(min_length=1, max_length=200)
    html_body: str = Field(min_length=1, max_length=100000)
    text_body: str = Field(min_length=1, max_length=100000)
    lead_name: str | None = Field(default=None, max_length=120)
    social_platform: Literal[
        "tiktok", "instagram", "youtube", "facebook", "twitch", "kick", "other"
    ] | None = None
    social_handle: str | None = Field(default=None, max_length=120)
    follower_count: int | None = Field(default=None, ge=0)
    lead_notes: str | None = Field(default=None, max_length=4000)

    @field_validator("recipient")
    @classmethod
    def validate_recipient(cls, value: str) -> str:
        value = value.strip()
        if not re.fullmatch(r"[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+", value):
            raise ValueError("Enter a valid recipient email address.")
        return value

    @field_validator("sender_handle")
    @classmethod
    def validate_sender_handle(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in {
            "verification",
            "marketing",
            "creator_partnerships",
            "finance",
        }:
            raise ValueError("Unsupported sender handle.")
        return value

    @field_validator("subject")
    @classmethod
    def validate_subject(cls, value: str) -> str:
        value = value.strip()
        if "\r" in value or "\n" in value:
            raise ValueError("Subject must be a single line.")
        return value

    @field_validator("social_handle", "lead_name")
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        return value.strip() if value else value
