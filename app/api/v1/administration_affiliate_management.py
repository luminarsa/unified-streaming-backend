from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.v1.administration_dependencies import get_current_admin
from app.db.session import get_db
from app.services.administration_affiliate_management import (
    get_managed_affiliate_detail,
    list_managed_affiliates,
)


router = APIRouter(
    prefix="/admin/affiliate-management",
    tags=["Administrator - Affiliate Management"],
)


@router.get("")
def admin_list_managed_affiliates(
    search: str | None = Query(default=None, max_length=320),
    status: Literal["approved", "suspended", "terminated"] | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    result = list_managed_affiliates(
        db=db, search=search, status=status, limit=limit, offset=offset
    )
    return {
        "success": True,
        "total": result["total"],
        "limit": limit,
        "offset": offset,
        "items": result["items"],
    }


@router.get("/{creator_id}")
def admin_get_managed_affiliate(
    creator_id: UUID,
    referrals_limit: int = Query(default=100, ge=1, le=500),
    referrals_offset: int = Query(default=0, ge=0),
    subscriptions_limit: int = Query(default=100, ge=1, le=500),
    subscriptions_offset: int = Query(default=0, ge=0),
    _auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    return get_managed_affiliate_detail(
        db=db,
        creator_id=creator_id,
        referrals_limit=referrals_limit,
        referrals_offset=referrals_offset,
        subscriptions_limit=subscriptions_limit,
        subscriptions_offset=subscriptions_offset,
    )
