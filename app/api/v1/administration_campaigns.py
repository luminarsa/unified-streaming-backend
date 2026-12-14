from datetime import date, timedelta
from app.core.timezone import now_sast, today_sast
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.v1.administration_dependencies import get_current_admin
from app.db.session import get_db
from app.schemas.administration_campaigns import (
    AdminCampaignCreateRequest,
    AdminCampaignStatusRequest,
    AdminCampaignUpdateRequest,
)
from app.services.administration_campaigns import (
    create_campaign,
    get_campaign,
    get_campaign_performance,
    get_campaign_overview,
    list_campaign_registrations,
    list_campaigns,
    set_campaign_status,
    update_campaign,
)

router = APIRouter(
    prefix="/admin/campaigns",
    tags=["Administrator - Campaign Management"],
)


@router.get("/overview")
def admin_campaign_overview(
    _auth: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    return {"success": True, **get_campaign_overview(db)}

@router.get("")
def admin_list_campaigns(
    search: str | None = Query(default=None, max_length=120),
    status: Literal["active", "paused", "expired", "exhausted"] | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _auth: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    return {"success": True, **list_campaigns(db, search, status, date_from, date_to, limit, offset)}


@router.post("", status_code=201)
def admin_create_campaign(
    payload: AdminCampaignCreateRequest,
    auth: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    return {"success": True, "campaign": create_campaign(db, payload, auth["admin"].id)}


@router.get("/{campaign_id}")
def admin_get_campaign(
    campaign_id: UUID,
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    _auth: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    return {"success": True, **get_campaign(db, campaign_id, date_from, date_to)}


@router.patch("/{campaign_id}")
def admin_update_campaign(
    campaign_id: UUID,
    payload: AdminCampaignUpdateRequest,
    auth: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    return {"success": True, "campaign": update_campaign(db, campaign_id, payload, auth["admin"].id)}


@router.patch("/{campaign_id}/status")
def admin_set_campaign_status(
    campaign_id: UUID,
    payload: AdminCampaignStatusRequest,
    auth: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    return {"success": True, "campaign": set_campaign_status(db, campaign_id, payload.is_active, auth["admin"].id)}


@router.get("/{campaign_id}/registrations")
def admin_list_campaign_registrations(
    campaign_id: UUID,
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _auth: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    return {"success": True, **list_campaign_registrations(db, campaign_id, date_from, date_to, limit, offset)}


@router.get("/{campaign_id}/performance")
def admin_campaign_performance(
    campaign_id: UUID,
    date_from: date = Query(default_factory=lambda: today_sast() - timedelta(days=29)),
    date_to: date = Query(default_factory=date.today),
    _auth: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    return {"success": True, **get_campaign_performance(db, campaign_id, date_from, date_to)}
