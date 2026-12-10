
import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.api.v1.dependencies import get_current_account_id, get_db
from app.services.card2crypto.callback import handle_card2crypto_callback


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/card2crypto",
    tags=["Card2Crypto"],
)


@router.post("/checkout")
def retired_card2crypto_checkout_endpoint() -> dict:
    """Card2Crypto checkout is retired; customers must use 1Voucher."""
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="Card2Crypto checkout has been retired. Please use 1Voucher checkout.",
    )


@router.get("/callback")
def card2crypto_payment_callback(
    number: str,
    callback_token: str,
    value_coin: str,
    coin: str,
    txid_in: str,
    txid_out: str,
    address_in: str | None = None,
    value_forwarded_coin: str | None = None,
    db: Session = Depends(get_db),
):
    """
    Receive Card2Crypto's payment notification.

    This endpoint is called by Card2Crypto, so it does not require
    the customer's normal login token.
    """

    try:
        handle_card2crypto_callback(
            db=db,
            number=number,
            callback_token=callback_token,
            value_coin=value_coin,
            coin=coin,
            txid_in=txid_in,
            txid_out=txid_out,
            address_in=address_in,
            value_forwarded_coin=value_forwarded_coin,
        )

        # Card2Crypto expects a successful HTTP response.
        return Response(status_code=status.HTTP_200_OK)

    except ValueError as exc:
        db.rollback()

        logger.warning(
            "Card2Crypto callback rejected for reference %s: %s",
            number,
            str(exc),
        )

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )

    except Exception:
        db.rollback()
        logger.exception(
            "Unexpected Card2Crypto callback error for reference %s",
            number,
        )

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to process Card2Crypto callback.",
        )



@router.get("/providers")
def retired_card2crypto_providers_endpoint() -> dict:
    """Card2Crypto provider discovery is retired with its checkout flow."""
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="Card2Crypto is no longer an available payment provider. Please use 1Voucher.",
    )
