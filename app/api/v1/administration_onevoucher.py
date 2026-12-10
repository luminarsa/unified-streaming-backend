from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.v1.administration_dependencies import get_current_admin
from app.db.session import get_db
from app.services.onevoucher_admin import (
    list_onevoucher_admin_queue,
    search_onevoucher_admin_history,
    reveal_onevoucher_pin,
    review_onevoucher,
    reverse_onevoucher_strike,
    reinstate_onevoucher_account,
)

router = APIRouter(prefix="/admin/onevoucher", tags=["Administrator 1Voucher"])


class VoucherReviewRequest(BaseModel):
    valid: bool
    notes: str | None = Field(default=None, max_length=2000)


class StrikeReversalRequest(BaseModel):
    reason: str = Field(min_length=5, max_length=1000)


class AccountReinstatementRequest(BaseModel):
    reason: str = Field(min_length=5, max_length=1000)
    reset_strikes: bool = False


@router.get("/queue")
def admin_onevoucher_queue(
    limit: int = Query(default=50, ge=1, le=200),
    auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    return list_onevoucher_admin_queue(db, auth_context, limit)


@router.get("/vouchers/{entry_uuid}/pin")
def admin_reveal_onevoucher_pin(
    entry_uuid: UUID,
    response: Response,
    auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
    response.headers["Pragma"] = "no-cache"
    return reveal_onevoucher_pin(db, auth_context, entry_uuid)


@router.post("/vouchers/{entry_uuid}/review")
def admin_review_onevoucher(
    entry_uuid: UUID,
    payload: VoucherReviewRequest,
    auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    try:
        return review_onevoucher(db, auth_context, entry_uuid, payload.valid, payload.notes)
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Unable to review this voucher.")


@router.post("/vouchers/{entry_uuid}/reverse-strike")
def admin_reverse_onevoucher_strike(
    entry_uuid: UUID,
    payload: StrikeReversalRequest,
    auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    try:
        return reverse_onevoucher_strike(db, auth_context, entry_uuid, payload.reason)
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Unable to reverse this voucher strike.")


@router.post("/accounts/{account_id}/reinstate")
def admin_reinstate_onevoucher_account(
    account_id: UUID,
    payload: AccountReinstatementRequest,
    auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    try:
        return reinstate_onevoucher_account(
            db, auth_context, account_id, payload.reset_strikes, payload.reason
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Unable to reinstate this account.")


@router.get("/history")
def admin_onevoucher_history(
    search: str | None = Query(default=None, max_length=320),
    status: str = Query(default="all"),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=25, ge=1, le=100),
    auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    return search_onevoucher_admin_history(
        db, auth_context, search, status, start_date, end_date, page, limit
    )
