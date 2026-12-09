import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.v1.dependencies import get_current_account_id
from app.db.session import get_db
from app.schemas.onevoucher import (
    OneVoucherCheckoutRequest,
    OneVoucherRedeemRequest,
)
from app.services.onevoucher import (
    OneVoucherError,
    create_onevoucher_checkout,
    get_onevoucher_transaction_status,
    redeem_onevoucher,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/onevoucher",
    tags=["1Voucher"],
)


@router.post("/checkout", status_code=status.HTTP_201_CREATED)
def create_onevoucher_checkout_endpoint(
    payload: OneVoucherCheckoutRequest,
    account_id: str = Depends(get_current_account_id),
    db: Session = Depends(get_db),
) -> dict:
    try:
        return create_onevoucher_checkout(
            db=db,
            account_id=UUID(str(account_id)),
            plan_id=payload.plan_id,
            idempotency_key=payload.idempotency_key,
        )
    except OneVoucherError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception:
        db.rollback()
        logger.exception("Unexpected 1Voucher checkout creation error.")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to create 1Voucher checkout.",
        )


@router.post("/redeem")
def redeem_onevoucher_endpoint(
    payload: OneVoucherRedeemRequest,
    account_id: str = Depends(get_current_account_id),
    db: Session = Depends(get_db),
) -> dict:
    try:
        return redeem_onevoucher(
            db=db,
            account_id=UUID(str(account_id)),
            transaction_id=payload.transaction_id,
            pin=payload.pin,
        )
    except OneVoucherError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except Exception:
        db.rollback()
        logger.exception("Unexpected 1Voucher redemption error.")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to process the 1Voucher submission.",
        )


@router.get("/transactions/{transaction_id}")
def get_onevoucher_status_endpoint(
    transaction_id: UUID,
    account_id: str = Depends(get_current_account_id),
    db: Session = Depends(get_db),
) -> dict:
    try:
        return {
            "success": True,
            "data": get_onevoucher_transaction_status(
                db=db,
                account_id=UUID(str(account_id)),
                transaction_id=transaction_id,
            ),
        }
    except OneVoucherError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
