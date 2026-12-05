from datetime import datetime
from pydantic import BaseModel, Field


class AdminDashboardHomeResponse(BaseModel):
    success: bool = True
    generated_at: datetime
    overview: dict
    recent_accounts: list[dict]
    recent_subscriptions: list[dict]
    recent_payments: list[dict]
    pending_creator_applications: list[dict]
    recent_admin_activity: list[dict]


class AdminDashboardQuery(BaseModel):
    limit: int = Field(default=10, ge=1, le=50)
