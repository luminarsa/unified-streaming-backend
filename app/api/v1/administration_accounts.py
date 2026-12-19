from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.v1.administration_dependencies import get_current_admin
from app.db.session import get_db
from app.schemas.administration_accounts import AdminAccountTrialCreateRequest
from app.services.administration_accounts import (
    admin_create_account_trial,
    get_admin_account_detail,
    list_admin_accounts,
)


router = APIRouter(
    prefix="/admin/accounts",
    tags=["Administrator - Accounts"],
)


@router.get("")
def admin_list_accounts(
    search: str | None = Query(default=None, max_length=320),
    status: str | None = Query(default=None, max_length=30),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    result = list_admin_accounts(
        db=db, search=search, status=status, limit=limit, offset=offset
    )
    return {
        "success": True,
        "total": result["total"],
        "limit": limit,
        "offset": offset,
        "items": result["items"],
    }


@router.get("/{account_id}")
def admin_get_account(
    account_id: UUID,
    _auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    result = get_admin_account_detail(db=db, account_id=account_id)
    if not result:
        raise HTTPException(status_code=404, detail="Account was not found.")
    return result



@router.post("/{account_id}/trial", status_code=201)
def admin_grant_account_trial(
    account_id: UUID,
    payload: AdminAccountTrialCreateRequest,
    auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    trial = admin_create_account_trial(
        db=db,
        account_id=account_id,
        admin_id=auth_context["admin"].id,
        trial_days=payload.trial_days,
    )
    return {
        "success": True,
        "message": "Free trial granted successfully.",
        "data": trial,
    }
