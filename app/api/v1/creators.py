from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.v1.dependencies import get_current_account_id
from app.db.session import get_db
from app.services.creator_program import (apply_for_creator, claim_creator_milestone_bonus, creator_dashboard, save_creator_payout_details)

router = APIRouter(prefix="/creators", tags=["Creator Programme"])


class CreatorMarketingChannelRequest(BaseModel):
    platform: str = Field(..., pattern="^(tiktok|facebook|instagram|twitch|kick)$")
    platform_username: str = Field(..., min_length=1, max_length=100)
    followers: int = Field(..., ge=0)


class CreatorApplicationRequest(BaseModel):
    display_name: str = Field(..., min_length=2, max_length=120)
    promotion_description: str | None = Field(default=None, max_length=4000)
    marketing_channels: list[CreatorMarketingChannelRequest] = Field(
        ..., min_length=1, max_length=5
    )


@router.post("/apply", status_code=201)
def submit_creator_application(
    payload: CreatorApplicationRequest,
    account_id: str = Depends(get_current_account_id),
    db: Session = Depends(get_db),
):
    try:
        application = apply_for_creator(
            db=db,
            account_id=account_id,
            display_name=payload.display_name,
            promotion_description=payload.promotion_description,
            marketing_channels=[
                channel.model_dump() for channel in payload.marketing_channels
            ],
        )
        return {
            "success": True,
            "message": "Creator application submitted for review.",
            "data": {
                "id": str(application.id),
                "status": application.status,
                "created_at": application.created_at,
            },
        }
    except HTTPException:
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Unable to submit creator application.")


@router.get("/me")
def get_creator_dashboard(
    account_id: str = Depends(get_current_account_id),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": creator_dashboard(db, account_id)}


@router.post("/bonuses/{bonus_id}/claim")
def claim_creator_bonus(
    bonus_id: str,
    account_id: str = Depends(get_current_account_id),
    db: Session = Depends(get_db),
):
    from uuid import UUID

    try:
        result = claim_creator_milestone_bonus(db=db, account_id=account_id, bonus_id=UUID(bonus_id))
        db.commit()
        return {"success": True, "message": "Milestone bonus added to your available earnings.", "data": result}
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Unable to claim milestone bonus.")


class CreatorPayoutDetailsRequest(BaseModel):
    payout_method: str = Field(..., pattern="^(payshap|capitec|eft)$")
    account_holder_name: str = Field(..., min_length=2, max_length=160)
    bank_name: str | None = Field(default=None, max_length=100)
    account_number: str | None = Field(default=None, min_length=4, max_length=40)
    branch_code: str | None = Field(default=None, max_length=20)
    payshap_phone: str | None = Field(default=None, min_length=8, max_length=20)


@router.put("/payout-details")
def update_creator_payout_details(
    payload: CreatorPayoutDetailsRequest,
    account_id: str = Depends(get_current_account_id),
    db: Session = Depends(get_db),
):
    try:
        result = save_creator_payout_details(
            db=db,
            account_id=account_id,
            payout_method=payload.payout_method,
            account_holder_name=payload.account_holder_name,
            bank_name=payload.bank_name,
            account_number=payload.account_number,
            branch_code=payload.branch_code,
            payshap_phone=payload.payshap_phone,
        )
        return {"success": True, "data": result}
    except HTTPException:
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Unable to save creator payout details.")
