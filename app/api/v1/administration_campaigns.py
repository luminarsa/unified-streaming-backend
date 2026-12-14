from datetime import date, timedelta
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
    result = list_campaigns(db, None, None, None, None, 100, 0)
    items = result["items"]
    totals = {
        "campaigns_total": result["total"],
        "campaigns_active": sum(1 for item in items if item["is_active"]),
        "registrations": sum(item["registrations"] for item in items),
        "verified_signups": sum(item["verified_signups"] for item in items),
        "trials_issued": sum(item["trials_issued"] for item in items),
        "paid_conversions": sum(item["paid_conversions"] for item in items),
    }
    totals["signup_to_paid_conversion_percent"] = (
        round(totals["paid_conversions"] * 100 / totals["registrations"], 2)
        if totals["registrations"] else 0
    )
    revenue = {}
    for item in items:
        for currency, amount in item["revenue_by_currency"].items():
            revenue[currency] = str(float(revenue.get(currency, 0)) + float(amount))
    return {"success": True, "totals": totals, "revenue_by_currency": revenue}


@router.get("")
def admin_list_campaigns(
    search: str | None = Query(default=None, max_length=120),
    status: Literal["active", "paused"] | None = Query(default=None),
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
    date_from: date = Query(default_factory=lambda: date.today() - timedelta(days=29)),
    date_to: date = Query(default_factory=date.today),
    _auth: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    return {"success": True, **get_campaign_performance(db, campaign_id, date_from, date_to)}
